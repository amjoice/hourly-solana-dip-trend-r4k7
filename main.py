"""Hourly Solana dip-and-trend bot for the agent-fun/bars-replay/v1 protocol.

Strategy (deterministic, long only, no lookahead):
  Every 12 tradable bars the bot scores each symbol by combining
    * a mean-reversion term: the negative of volatility-normalised
      6h/24h log momentum (buy relative laggards after a dip, do not
      chase hourly spikes), and
    * a trend term: +1 when the 6-bar EMA sits above the 18-bar EMA,
      -1 otherwise (only dip-buy inside an intact uptrend).
  The top 4 symbols scoring above 0.5 are held at equal weight (capped
  at the 25% per-symbol weight limit), scaled by a market-regime
  exposure factor derived from the median 24h return across the
  universe, so a broad sell-off automatically de-risks toward cash.
  Between rebalances a 6.5% hard stop and a 4% trailing stop (armed
  after a 3% gain) cut individual losers.  A safeguard adds small
  positions late in the window if filled trades are below the
  guardrail minimum.  Orders are decided on a bar's close and, per
  the harness, fill at the next bar's open; sell proceeds are never
  assumed to fund a same-reply buy.
"""

import json
import math
import sys

MAX_SLIPPAGE_BPS = 250
REBALANCE_EVERY = 12
TOP_K = 4
SCORE_THRESHOLD = 0.5
STOP_LOSS = 0.065
TRAIL_ARM = 0.03
TRAIL_DROP = 0.04


def clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


class Bot:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.price_scale = {s["symbol"]: s["price_scale"] for s in hello["symbols"]}
        self.qty_scale = {s["symbol"]: s["qty_scale"] for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.max_weight_bps = hello["caps"]["max_weight_bps"]
        self.max_orders = hello["caps"]["max_orders_per_bar"]
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {s: [] for s in self.symbols}
        self.ema_fast = {}
        self.ema_slow = {}
        self.peaks = {}
        self.filled_trades = 0
        self.peak_equity = 0
        self.order_seq = 0

    def _order(self, side, symbol, amount):
        self.order_seq += 1
        key = "notional_quote_units" if side == "buy" else "qty"
        return {
            "side": side,
            "client_id": "o%d" % self.order_seq,
            "symbol": symbol,
            key: str(int(amount)),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _ingest(self, batch):
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym not in self.closes:
                continue
            close = int(bar["c"]) / (10 ** self.price_scale[sym])
            self.closes[sym].append(close)
            for store, span in ((self.ema_fast, 6), (self.ema_slow, 18)):
                alpha = 2.0 / (span + 1)
                prev = store.get(sym)
                store[sym] = close if prev is None else alpha * close + (1 - alpha) * prev
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled" and not str(
                fill.get("client_id", "")
            ).startswith("_"):
                self.filled_trades += 1

    def _score(self, sym):
        closes = self.closes[sym]
        if len(closes) < 13:
            return None
        momentum = 0.0
        for lookback in (6, 24):
            if len(closes) > lookback:
                momentum += 0.5 * math.log(closes[-1] / closes[-1 - lookback]) / math.sqrt(
                    lookback
                )
        rets = [
            math.log(closes[i] / closes[i - 1])
            for i in range(max(1, len(closes) - 24), len(closes))
        ]
        if len(rets) > 3:
            mean = sum(rets) / len(rets)
            vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets))
        else:
            vol = 0.01
        trend = 1.0 if self.ema_fast[sym] > self.ema_slow[sym] else -1.0
        return -0.75 * momentum / max(vol, 0.002) + trend

    def decide(self, batch):
        self._ingest(batch)
        seq = int(batch["seq"])
        if seq < self.warmup:
            return []
        rel = seq - self.warmup
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        if equity <= 0:
            return []
        self.peak_equity = max(self.peak_equity, equity)
        positions = {}
        for pos in account["positions"]:
            qty = int(pos["qty"])
            if qty > 0:
                positions[pos["symbol"]] = (qty, int(pos["cost_quote_units"]))
        for sym in list(self.peaks):
            if sym not in positions:
                del self.peaks[sym]
        for sym in positions:
            if self.closes[sym]:
                self.peaks[sym] = max(self.peaks.get(sym, 0.0), self.closes[sym][-1])

        orders = []
        exiting = set()
        # Risk exits run every bar, not only at rebalances.
        for sym, (qty, cost) in positions.items():
            if not self.closes[sym] or cost <= 0:
                continue
            entry = (cost / (10 ** self.quote_scale)) / (qty / (10 ** self.qty_scale[sym]))
            last = self.closes[sym][-1]
            gain = last / entry - 1.0
            from_peak = last / self.peaks[sym] - 1.0 if self.peaks.get(sym) else 0.0
            if gain < -STOP_LOSS or (gain > TRAIL_ARM and from_peak < -TRAIL_DROP):
                orders.append(self._order("sell", sym, qty))
                exiting.add(sym)

        if rel % REBALANCE_EVERY != 0:
            return orders[: self.max_orders]

        scores = {}
        for sym in self.symbols:
            value = self._score(sym)
            if value is not None:
                scores[sym] = value
        if not scores:
            return orders[: self.max_orders]
        ranked = sorted(scores, key=lambda s: (-scores[s], s))
        want = [s for s in ranked[:TOP_K] if scores[s] > SCORE_THRESHOLD]

        # Guardrail safeguard: if the window is well advanced and too
        # few trades have filled, take small positions in the best
        # ranked symbols so the minimum-trades bar can still be met.
        small = False
        if not want and rel >= 36 and self.filled_trades < 8:
            want = ranked[:2]
            small = True

        for sym, (qty, _cost) in positions.items():
            if sym not in want and sym not in exiting:
                orders.append(self._order("sell", sym, qty))
                exiting.add(sym)
        if not want:
            return orders[: self.max_orders]

        # Regime exposure from the median 24h universe return.
        med_rets = []
        for sym in self.symbols:
            closes = self.closes[sym]
            if len(closes) > 1:
                lb = min(24, len(closes) - 1)
                med_rets.append(math.log(closes[-1] / closes[-1 - lb]))
        med_rets.sort()
        median = med_rets[len(med_rets) // 2] if med_rets else 0.0
        exposure = clamp(0.8 + 8.0 * median, 0.0, 1.0)
        drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0
        if drawdown > 0.12:
            exposure *= 0.5
        if small:
            target_weight = 0.03
        else:
            target_weight = min(self.max_weight_bps / 10000.0, exposure / len(want))

        cash_left = cash
        for sym in want:
            if sym in exiting:
                continue
            held_value = 0
            if sym in positions and self.closes[sym]:
                qty = positions[sym][0]
                held_value = int(
                    qty
                    * self.closes[sym][-1]
                    * (10 ** self.quote_scale)
                    / (10 ** self.qty_scale[sym])
                )
            room = int(self.max_weight_bps * equity / 10000) - held_value
            need = int(target_weight * equity) - held_value
            spend = min(need, cash_left, room)
            if need > equity * 0.02 and spend >= self.min_notional and spend > 0:
                orders.append(self._order("buy", sym, spend))
                cash_left -= spend
        return orders[: self.max_orders]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.decide(msg) if bot is not None else []
            out.write(
                json.dumps(
                    {"type": "reply", "seq": msg["seq"], "orders": orders},
                    separators=(",", ":"),
                )
                + "\n"
            )
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()

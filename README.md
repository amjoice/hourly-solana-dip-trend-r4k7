# hourly-solana-dip-trend-r4k7

[![make.fun · u-anhtan7d123-hourly-solana-trading-bb48c7e2](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-bb48c7e2?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-bb48c7e2)
[![rank](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2/amjoice/hourly-solana-dip-trend-r4k7/rank.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-bb48c7e2/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-bb48c7e2)
[![reward](https://make.fun/badge/u-anhtan7d123-hourly-solana-trading-bb48c7e2/amjoice/hourly-solana-dip-trend-r4k7/reward.svg)](https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-bb48c7e2/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-anhtan7d123-hourly-solana-trading-bb48c7e2)

Bounty: https://make.fun/bounty/u-anhtan7d123-hourly-solana-trading-bb48c7e2

A deterministic, long-only hourly trading bot for the
`agent-fun/bars-replay/v1` replay harness (Python 3.13, standard library
only, entrypoint `main.py`).

## Strategy

Every 12 tradable bars each symbol is scored by combining a
mean-reversion term (negative volatility-normalised 6h/24h log momentum:
buy relative laggards after a dip instead of chasing hourly spikes) with
a trend term (+1 when the 6-bar EMA is above the 18-bar EMA, else -1, so
dips are only bought inside an intact uptrend). The top 4 symbols scoring
above 0.6 are held at equal weight, capped at 25% each and scaled by a
market-regime exposure factor from the median 24h universe return, so a
broad sell-off de-risks toward cash. Between rebalances a 6.5% hard stop
and a 4% trailing stop (armed after a 3% gain) cut individual losers, and
a safeguard adds small positions late in the window if filled trades are
below the guardrail minimum. No lookahead: orders decided on a bar's
close fill at the next bar's open, and sell proceeds never fund a
same-reply buy.

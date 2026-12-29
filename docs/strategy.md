# Strategy: Delta-Neutral Funding Carry

The bot maintains a delta-neutral BTC position to collect perpetual funding.
It goes long spot BTC-USD and short BTC-PERP.HYPERLIQUID simultaneously.
Both legs use the same notional, minimizing directional BTC price exposure.
The target size is 70% of account equity for each leg.

While hourly funding is at or above -0.000002, the bot builds and rebalances the carry position.
When hourly funding falls below -0.000002, it unwinds both legs to zero.
It stays flat until funding recovers to the entry threshold.

Every order is tagged with client_order_id `mf1.<commit8>.<n>`.
Here `commit8` is the first eight hexadecimal characters of the submitted commit.
The sequence number `n` uniquely identifies orders within the run.

Order sizes are chunked to reduce market impact and respect venue limits.
No API keys or other secrets are stored in this repository.

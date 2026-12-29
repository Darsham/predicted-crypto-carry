# Delta-Neutral Funding Carry

The strategy holds long BTC-USD spot and short BTC-PERP.HYPERLIQUID at equal target notionals.
This pairing is designed to offset BTC price movement while the short perpetual collects funding.
Each leg targets 70% of account equity when hourly funding is at or above -0.000002.
Below that threshold, the target becomes zero and both positions are reduced.
Orders are split into chunks no larger than 25% of equity, with eight orders available per cycle.
A tolerance band prevents repeated trades for small price-driven imbalances.
Hyperliquid supplies BTC mark price and funding; Kraken supplies a fallback BTC midpoint.
The bot re-reads account equity and positions every cycle rather than assuming prior fills.

Funding can turn negative, making the position expensive before an exit completes.
Spot and perpetual fills can diverge, leaving temporary directional exposure.
Mark-price differences, trading fees, spread, slippage, and borrow costs can exceed funding income.
API outages or rejected orders can delay rebalancing, while liquidation remains possible under stress.
The strategy is not risk-free and position sizing must respect account and venue constraints.
No credentials are stored in the repository; the predicted.gg key is read only from the environment.

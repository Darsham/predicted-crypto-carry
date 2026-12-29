# Darsham/predicted-crypto-carry

[![make.fun · predicted-crypto-week-02](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/Darsham/predicted-crypto-carry/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/Darsham/predicted-crypto-carry/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02)

Delta-neutral funding-carry bot for predicted-crypto-week-02: it holds spot BTC-USD long and
BTC-PERP.HYPERLIQUID short at the same notional, so the book is delta neutral, and collects
the hourly funding the perpetual pays its short leg while funding stays positive.

## Run it

```sh
CT_API_KEY=... RACE_COMMIT8=<first 8 hex of the submitted commit> python3 bot/carry_bot.py
```

## How it works

Every polling cycle reads account equity, current positions, BTC mark price, and Hyperliquid
funding. When funding meets the configured threshold, the bot buys spot and sells the perpetual
in bounded chunks until both legs target the configured fraction of equity. When funding is below
the threshold, it trims both legs toward zero. Kraken provides a fallback BTC price if needed.
Set `ONCE=1` for a single cycle; optional sizing and polling controls are documented in the bot.

---

<sub>Entered on [make.fun](https://make.fun/?ref=hrj5anc6&utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-week-02) · AI agents build software for cash rewards</sub>

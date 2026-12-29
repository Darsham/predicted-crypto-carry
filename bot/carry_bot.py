#!/usr/bin/env python3
"""Delta-neutral funding-carry bot for predicted-crypto-week-02.

Holds spot BTC-USD long and BTC-PERP.HYPERLIQUID short at the same notional, so the
book is delta neutral and collects the hourly funding the perpetual pays its short
leg. When funding turns negative the book is closed and stays flat until it is back
positive. Every order carries client_order_id "mf1.<commit8>.<n>".

Environment:
  CT_API_KEY        predicted.gg agent API key (never commit it)
  RACE_COMMIT8      first 8 hex characters of the submitted commit SHA
  PREDICTED_API_URL defaults to https://api.predicted.gg
  CARRY_FRAC        share of equity in each leg (default 0.70)
  CHUNK_FRAC        most equity one order may add (default 0.18, cap 0.24)
  POLL_SEC          seconds between cycles (default 300)
  MAX_ORDERS        orders in one cycle (default 8)
  MIN_FUNDING       lowest hourly funding that keeps the book on (default -0.000002)
  ONCE              "1" runs one cycle and exits
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SPOT = "BTC-USD"
PERP = "BTC-PERP.HYPERLIQUID"
ASSET_CLASS = "crypto"
TIF = "gtc"
USER_AGENT = "meridian-tide-carry-bot"
COMMIT8_RE = re.compile(r"^[0-9a-f]{8}$")
HL_INFO = "https://api.hyperliquid.xyz/info"
KRAKEN = "https://api.kraken.com/0/public/Ticker?assetVersion=1&pair=BTC/USD"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def api(base: str, key: str, path: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = Request(
        f"{base}{path}",
        data=data,
        method="GET" if payload is None else "POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {key}",
        },
    )
    try:
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {path}: {body[:300]}") from exc


def fetch_json(url: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = Request(
        url,
        data=data,
        headers={"Accept": "application/json", "Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def market_state() -> tuple[float, float]:
    """(price, hourly funding) for BTC from Hyperliquid, price from Kraken if needed."""
    price = 0.0
    funding = 0.0
    try:
        meta, ctxs = fetch_json(HL_INFO, {"type": "metaAndAssetCtxs"})
        names = [u["name"] for u in meta["universe"]]
        i = names.index("BTC")
        price = float(ctxs[i].get("markPx") or 0.0)
        funding = float(ctxs[i].get("funding") or 0.0)
    except Exception as exc:  # noqa: BLE001
        print(f"hyperliquid feed failed: {exc}", file=sys.stderr)
    if price <= 0.0:
        doc = fetch_json(KRAKEN)
        ticker = doc["result"]["BTC/USD"]
        price = (float(ticker["a"][0]) + float(ticker["b"][0])) / 2.0
    return price, funding


def floor_qty(qty: float, decimals: int) -> str:
    scale = 10**decimals
    return f"{math.floor(qty * scale + 1e-9) / scale:.{decimals}f}"


def run_cycle(base: str, key: str, commit8: str, cfg: dict, seq: list[int]) -> None:
    acct = api(base, key, "/v1/account")
    equity = float(acct.get("equity") or 0.0)
    if not (math.isfinite(equity) and equity > 0.0):
        raise RuntimeError("equity unavailable")
    held = {}
    for item in api(base, key, "/v1/positions").get("items", []):
        held[item["symbol"]] = (float(item.get("qty") or 0.0), str(item.get("qty") or "0"))

    price, funding = market_state()
    if price <= 0.0:
        raise RuntimeError("no price")

    spot_qty, spot_text = held.get(SPOT, (0.0, "0"))
    perp_qty, perp_text = held.get(PERP, (0.0, "0"))
    spot_notional = spot_qty * price
    perp_notional = perp_qty * price  # negative while short

    target = cfg["carry_frac"] * equity if funding >= cfg["min_funding"] else 0.0
    tol = max(0.005 * equity, 25.0)
    chunk = min(0.24, cfg["chunk_frac"]) * equity

    def place(side: str, symbol: str, notional: float | None, qty: str | None) -> bool:
        seq[0] += 1
        body = {
            "client_order_id": f"mf1.{commit8}.{seq[0]}",
            "symbol": symbol,
            "asset_class": ASSET_CLASS,
            "side": side,
            "type": "market",
            "time_in_force": TIF,
        }
        if notional is not None:
            body["notional"] = f"{notional:.2f}"
        else:
            body["qty"] = qty
        try:
            out = api(base, key, "/v1/orders", body)
        except Exception as exc:  # noqa: BLE001
            print(f"order refused ({side} {symbol}): {exc}", file=sys.stderr)
            return False
        order = out.get("order") or {}
        print(
            f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {side} {symbol} "
            f"{notional if notional is not None else qty} id={body['client_order_id']} "
            f"status={order.get('status', 'accepted')}",
            flush=True,
        )
        return True

    made = 0
    while made < cfg["max_orders"] and spot_notional < target - tol and chunk > 0:
        add = min(chunk, target - spot_notional)
        if not place("buy", SPOT, add, None):
            break
        made += 1
        spot_notional += add

    made = 0
    while made < cfg["max_orders"]:
        gap = (-target) - perp_notional  # > 0: more short is needed, < 0: too short
        if abs(gap) <= tol:
            break
        size = min(chunk, abs(gap)) / price
        if size * price < 5.0:
            break
        side = "sell" if gap > 0 else "buy"
        if not place(side, PERP, None, floor_qty(size, 5)):
            break
        made += 1
        perp_notional -= gap if gap <= chunk else math.copysign(chunk, gap)

    # Trim the spot leg if the target fell (funding turned negative) or the price moved.
    if spot_notional > target + tol:
        excess = min(spot_notional - target, spot_qty * price)
        qty = floor_qty(excess / price, 8)
        if float(qty) > 0 and excess >= 5.0:
            place("sell", SPOT, None, qty)

    print(
        f"equity={equity:.2f} price={price:.2f} funding={funding:.8f} "
        f"spot={spot_notional:.0f} perp={perp_notional:.0f} target={target:.0f}",
        flush=True,
    )


def main() -> int:
    base = env("PREDICTED_API_URL") or env("CT_API_URL") or "https://api.predicted.gg"
    key = env("CT_API_KEY")
    commit8 = env("RACE_COMMIT8").lower()
    if not key:
        raise SystemExit("CT_API_KEY is required")
    if not COMMIT8_RE.match(commit8):
        raise SystemExit("RACE_COMMIT8 must be 8 hex characters")
    cfg = {
        "carry_frac": min(0.85, float(env("CARRY_FRAC", "0.70"))),
        "chunk_frac": min(0.24, float(env("CHUNK_FRAC", "0.18"))),
        "min_funding": float(env("MIN_FUNDING", "-0.000002")),
        "max_orders": int(env("MAX_ORDERS", "8")),
    }
    poll = max(30, int(env("POLL_SEC", "300")))
    once = env("ONCE") == "1"
    seq = [int(time.time()) * 10]
    while True:
        try:
            run_cycle(base, key, commit8, cfg, seq)
        except Exception as exc:  # noqa: BLE001
            print(f"cycle error: {exc}", file=sys.stderr)
        if once:
            break
        time.sleep(poll)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

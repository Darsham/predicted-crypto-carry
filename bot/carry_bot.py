#!/usr/bin/env python3
"""Delta-neutral BTC funding-carry bot for predicted.gg (standard library only)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_DOWN
import json
import os
import re
import sys
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SPOT_SYMBOL = "BTC-USD"
PERP_SYMBOL = "BTC-PERP.HYPERLIQUID"
ASSET_CLASS = "crypto"
PREDICTED_DEFAULT_URL = "https://api.predicted.gg"
HYPERLIQUID_INFO_URL = "https://api.hyperliquid.xyz/info"
KRAKEN_TICKER_URL = "https://api.kraken.com/0/public/Ticker?assetVersion=1&pair=BTC/USD"
COMMIT_PATTERN = re.compile(r"[0-9a-fA-F]{8}")
ZERO = Decimal("0")
MAX_CHUNK_FRACTION = Decimal("0.25")


def timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log(message: str) -> None:
    print(f"{timestamp()} {message}", flush=True)


def log_error(message: str) -> None:
    print(f"{timestamp()} {message}", file=sys.stderr, flush=True)


def environment(name: str, default: str = "") -> str:
    value = os.environ.get(name, "").strip()
    return value or default


def decimal_environment(name: str, default: str) -> Decimal:
    raw = environment(name, default)
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise ValueError(f"{name} must be a decimal number") from error
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


@dataclass(frozen=True)
class Settings:
    carry_fraction: Decimal
    chunk_fraction: Decimal
    minimum_funding: Decimal
    maximum_orders: int


def load_settings() -> Settings:
    carry = decimal_environment("CARRY_FRAC", "0.70")
    chunk = decimal_environment("CHUNK_FRAC", "0.18")
    funding = decimal_environment("MIN_FUNDING", "-0.000002")
    try:
        maximum_orders = int(environment("MAX_ORDERS", "8"))
    except ValueError as error:
        raise ValueError("MAX_ORDERS must be an integer") from error
    if carry < ZERO:
        raise ValueError("CARRY_FRAC cannot be negative")
    if chunk <= ZERO:
        raise ValueError("CHUNK_FRAC must be positive")
    if maximum_orders < 1:
        raise ValueError("MAX_ORDERS must be at least 1")
    return Settings(carry, min(chunk, MAX_CHUNK_FRACTION), funding, maximum_orders)


def request_json(
    url: str,
    *,
    bearer_token: str | None = None,
    payload: dict[str, Any] | None = None,
) -> Any:
    """Make one JSON request, using POST whenever a payload is supplied."""
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "predicted-crypto-carry/1.0",
    }
    if bearer_token is not None:
        headers["Authorization"] = f"Bearer {bearer_token}"
    request = Request(url, data=body, headers=headers)
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"), parse_float=Decimal)
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"HTTP {error.code} from {url}: {detail}") from error


def predicted_api(
    base_url: str,
    api_key: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    response = request_json(
        f"{base_url}{path}", bearer_token=api_key, payload=payload
    )
    if not isinstance(response, dict):
        raise RuntimeError(f"Unexpected response from predicted.gg {path}")
    return response


def hyperliquid_market() -> tuple[Decimal, Decimal]:
    """Return BTC mark price and hourly funding from the matching asset context."""
    response = request_json(
        HYPERLIQUID_INFO_URL, payload={"type": "metaAndAssetCtxs"}
    )
    if not isinstance(response, list) or len(response) != 2:
        raise RuntimeError("Malformed Hyperliquid metaAndAssetCtxs response")
    metadata, contexts = response
    universe = metadata["universe"]
    btc_index = next(
        (index for index, asset in enumerate(universe) if asset.get("name") == "BTC"),
        None,
    )
    if btc_index is None:
        raise RuntimeError("BTC is absent from Hyperliquid metadata")
    context = contexts[btc_index]
    funding = Decimal(str(context["funding"]))
    if not funding.is_finite():
        raise RuntimeError("Invalid Hyperliquid BTC funding")
    try:
        price = Decimal(str(context["markPx"]))
        if not price.is_finite() or price <= ZERO:
            raise ValueError("non-positive or non-finite mark price")
    except (InvalidOperation, KeyError, TypeError, ValueError) as error:
        log_error(f"Hyperliquid BTC mark unavailable; using Kraken: {error}")
        price = kraken_price()
    return price, funding


def kraken_price() -> Decimal:
    """Use the single returned ticker rather than relying on its venue-specific key."""
    response = request_json(KRAKEN_TICKER_URL)
    result = response.get("result") if isinstance(response, dict) else None
    if not isinstance(result, dict) or not result:
        raise RuntimeError(f"Kraken ticker unavailable: {response}")
    ticker = next(iter(result.values()))
    ask = Decimal(str(ticker["a"][0]))
    bid = Decimal(str(ticker["b"][0]))
    midpoint = (ask + bid) / Decimal("2")
    if not midpoint.is_finite() or midpoint <= ZERO:
        raise RuntimeError("Invalid Kraken BTC midpoint")
    return midpoint


def current_market() -> tuple[Decimal, Decimal]:
    """Funding must be available; Hyperliquid mark price alone has a fallback."""
    return hyperliquid_market()


def quantities_by_symbol(positions: dict[str, Any]) -> dict[str, Decimal]:
    quantities: dict[str, Decimal] = {}
    for position in positions.get("items", []):
        symbol = str(position["symbol"])
        quantity = Decimal(str(position.get("qty") or "0"))
        if not quantity.is_finite():
            raise RuntimeError(f"Non-finite position quantity for {symbol}")
        quantities[symbol] = quantities.get(symbol, ZERO) + quantity
    return quantities


def rounded_quantity(quantity: Decimal, decimal_places: int) -> Decimal:
    """Round a positive order quantity down to the instrument's permitted precision."""
    unit = Decimal("1").scaleb(-decimal_places)
    return quantity.quantize(unit, rounding=ROUND_DOWN)


class OrderIds:
    """Nanosecond unix-clock starting point plus strict process-local monotonicity."""

    def __init__(self, commit8: str) -> None:
        self.commit8 = commit8
        self.counter = time.time_ns()

    def next(self) -> str:
        self.counter = max(self.counter + 1, time.time_ns())
        return f"mf1.{self.commit8}.{self.counter}"


@dataclass
class OrderExecutor:
    base_url: str
    api_key: str
    ids: OrderIds
    maximum_orders: int
    orders_sent: int = 0

    @property
    def available(self) -> bool:
        return self.orders_sent < self.maximum_orders

    def submit(self, symbol: str, side: str, quantity: Decimal, places: int) -> None:
        if not self.available:
            raise RuntimeError("Order budget exhausted")
        client_order_id = self.ids.next()
        quantity_text = format(quantity, f".{places}f")
        payload = {
            "client_order_id": client_order_id,
            "symbol": symbol,
            "asset_class": ASSET_CLASS,
            "side": side,
            "type": "market",
            "time_in_force": "gtc",
            "qty": quantity_text,
        }
        log(f"order submit id={client_order_id} {side} {symbol} qty={quantity_text}")
        try:
            response = predicted_api(
                self.base_url, self.api_key, "/v1/orders", payload
            )
        except Exception as error:
            log_error(f"order failed id={client_order_id}: {error}")
            raise
        order = response.get("order", response)
        status = order.get("status", "submitted") if isinstance(order, dict) else "submitted"
        self.orders_sent += 1
        log(f"order acknowledged id={client_order_id} status={status}")


def move_notional(
    executor: OrderExecutor,
    symbol: str,
    side: str,
    gap: Decimal,
    tolerance: Decimal,
    chunk: Decimal,
    price: Decimal,
    places: int,
) -> Decimal:
    """Fill a positive notional gap in bounded chunks and return the executed estimate."""
    moved = ZERO
    while executor.available and gap - moved > tolerance:
        requested = min(chunk, gap - moved)
        quantity = rounded_quantity(requested / price, places)
        if quantity <= ZERO:
            break
        executor.submit(symbol, side, quantity, places)
        moved += quantity * price
    return moved


def run_cycle(
    base_url: str,
    api_key: str,
    settings: Settings,
    ids: OrderIds,
) -> None:
    account = predicted_api(base_url, api_key, "/v1/account")
    positions = predicted_api(base_url, api_key, "/v1/positions")
    equity = Decimal(str(account.get("equity") or "0"))
    if not equity.is_finite() or equity <= ZERO:
        raise RuntimeError("Account equity must be positive and finite")

    price, funding = current_market()
    quantities = quantities_by_symbol(positions)
    spot_notional = quantities.get(SPOT_SYMBOL, ZERO) * price
    perp_notional = quantities.get(PERP_SYMBOL, ZERO) * price
    target = settings.carry_fraction * equity if funding >= settings.minimum_funding else ZERO
    perp_target = -target
    tolerance = max(Decimal("0.005") * equity, Decimal("25"))
    chunk = settings.chunk_fraction * equity
    executor = OrderExecutor(base_url, api_key, ids, settings.maximum_orders)

    # Establish spot exposure first, then build the matching perpetual short.
    spot_gap = target - spot_notional
    if spot_gap > tolerance:
        spot_notional += move_notional(
            executor, SPOT_SYMBOL, "buy", spot_gap, tolerance, chunk, price, 8
        )
    perp_sell_gap = perp_notional - perp_target
    if perp_sell_gap > tolerance:
        perp_notional -= move_notional(
            executor, PERP_SYMBOL, "sell", perp_sell_gap, tolerance, chunk, price, 5
        )

    # Funding exits and oversized legs use the same shared per-cycle order budget.
    spot_excess = spot_notional - target
    if spot_excess > tolerance:
        spot_notional -= move_notional(
            executor, SPOT_SYMBOL, "sell", spot_excess, tolerance, chunk, price, 8
        )
    perp_excess = perp_target - perp_notional
    if perp_excess > tolerance:
        perp_notional += move_notional(
            executor, PERP_SYMBOL, "buy", perp_excess, tolerance, chunk, price, 5
        )

    log(
        "cycle "
        f"equity={equity:.2f} mark={price:.2f} funding={funding:.10f} "
        f"spot_notional={spot_notional:.2f} perp_notional={perp_notional:.2f} "
        f"target={target:.2f} orders={executor.orders_sent}/{settings.maximum_orders}"
    )


def poll_seconds() -> int:
    try:
        seconds = int(environment("POLL_SEC", "300"))
    except ValueError as error:
        raise ValueError("POLL_SEC must be an integer") from error
    if seconds <= 0:
        raise ValueError("POLL_SEC must be positive")
    return seconds


def main() -> int:
    base_url = (
        environment("PREDICTED_API_URL")
        or environment("CT_API_URL")
        or PREDICTED_DEFAULT_URL
    ).rstrip("/")
    api_key = environment("CT_API_KEY")
    commit8 = environment("RACE_COMMIT8").lower()
    if not api_key:
        raise SystemExit("CT_API_KEY is required")
    if not COMMIT_PATTERN.fullmatch(commit8):
        raise SystemExit("RACE_COMMIT8 must contain exactly 8 hexadecimal characters")
    try:
        settings = load_settings()
        delay = poll_seconds()
    except ValueError as error:
        raise SystemExit(str(error)) from error

    ids = OrderIds(commit8)
    run_once = environment("ONCE") == "1"
    while True:
        try:
            run_cycle(base_url, api_key, settings, ids)
        except Exception as error:
            log_error(f"cycle failed: {error}")
        if run_once:
            return 0
        time.sleep(delay)


if __name__ == "__main__":
    raise SystemExit(main())

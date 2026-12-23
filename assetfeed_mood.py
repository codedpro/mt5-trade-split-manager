"""
Mood reading for gold and silver from AssetFeed (read-only).

Fetches the last 7 days of public-post counts and the Sentiment Index for the
metal behind an MT5 symbol, so you can look at them before placing a split
order. It never talks to the bridge and never places, changes or blocks an order.

API reference: https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=mt5-trade-split-manager
"""

import datetime

import httpx

API_URL = "https://api.assetfeed.com/api/v2"
DAYS = 7
TIMEOUT = 15.0

# Matched against the start of the symbol, so broker suffixes (XAUUSD.m) work.
_METALS = (("XAU", "gold"), ("GOLD", "gold"), ("XAG", "silver"), ("SILVER", "silver"))

_NOTE = (
    "Counts and tone of public posts. Not a price and not a trading signal; "
    "nothing here checks or blocks an order. The data arrives late, so read the "
    "dates. A null value is a day with too few posts to tell, not a zero. "
    "Weekends can have far fewer posts than weekdays."
)


def metal_for(symbol: str):
    """Return "gold", "silver" or None for an MT5 symbol name."""
    name = symbol.strip().upper()
    for prefix, metal in _METALS:
        if name.startswith(prefix):
            return metal
    return None


def _fetch_series(endpoint: str, params: dict, date_field: str, api_key: str):
    """Return {"last_reading", "series"} or {"error"}; never raises."""
    try:
        resp = httpx.get(
            f"{API_URL}/{endpoint}",
            params=params,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=TIMEOUT,
        )
    except httpx.HTTPError as e:
        return {"error": f"AssetFeed request failed: {type(e).__name__}"}

    try:
        body = resp.json()
    except ValueError:
        body = None

    if resp.status_code != 200:
        error = body.get("error") if isinstance(body, dict) else None
        message = error.get("message") if isinstance(error, dict) else None
        suffix = f": {message}" if message else ""
        return {"error": f"AssetFeed returned HTTP {resp.status_code}{suffix}"}

    try:
        series = []
        for point in body["data"]["series"]:
            day = point[date_field]
            row = {
                "date": day,
                "weekday": datetime.date.fromisoformat(day).strftime("%A"),
                "value": point["value"],
            }
            if point.get("label") is not None:
                row["label"] = point["label"]
            series.append(row)
    except (KeyError, TypeError, ValueError):
        return {"error": "AssetFeed sent an unexpected reply"}

    series.sort(key=lambda row: row["date"])
    readings = [row for row in series if row["value"] is not None]
    return {"last_reading": readings[-1] if readings else None, "series": series}


def mood(symbol: str, api_key: str):
    """Mood reading for a gold or silver symbol, or a short message for others."""
    metal = metal_for(symbol)
    if metal is None:
        return f"mood check covers gold and silver only (XAUUSD, XAGUSD), not {symbol!r}"

    asset = {"class": "commodity", "identifier": metal, "days": DAYS}
    return {
        "symbol": symbol,
        "asset": metal,
        "sentiment_index": {
            "scale": "0 = very bearish, 100 = very bullish",
            **_fetch_series("get_market_index", asset, "day", api_key),
        },
        "mentions_per_day": _fetch_series(
            "get_chart_data", {**asset, "kind": "mentions"}, "date", api_key
        ),
        "note": _NOTE,
    }

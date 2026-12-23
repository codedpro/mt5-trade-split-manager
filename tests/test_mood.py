"""Tests for the AssetFeed mood check. All replies are mocked; no network."""

import datetime
import importlib
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import assetfeed_mood  # noqa: E402

# Seven days ending the day before yesterday, as the API can deliver them.
_LAST = datetime.date.today() - datetime.timedelta(days=2)
_DAYS = [(_LAST - datetime.timedelta(days=n)).isoformat() for n in range(6, -1, -1)]


def _index_reply(values):
    series = [
        {"day": d, "value": v, "label": None if v is None else "Neutral"}
        for d, v in zip(_DAYS, values)
    ]
    return httpx.Response(200, json={"success": True, "data": {"series": series}, "meta": None})


def _mentions_reply(values):
    series = [{"date": d, "value": v} for d, v in zip(_DAYS, values)]
    return httpx.Response(200, json={"success": True, "data": {"series": series}, "meta": None})


def _mock_api(monkeypatch, index, mentions):
    calls = []

    def _get(url, params=None, headers=None, timeout=None):
        calls.append((url, params, headers))
        reply = index if url.endswith("/get_market_index") else mentions
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(assetfeed_mood.httpx, "get", _get)
    return calls


@pytest.mark.parametrize(
    "symbol, metal",
    [
        ("XAUUSD", "gold"),
        ("xauusd.m", "gold"),
        ("GOLD", "gold"),
        ("XAGUSD", "silver"),
        ("SILVERm", "silver"),
        ("EURUSD", None),
        ("BTCUSD", None),
    ],
)
def test_symbol_mapping(symbol, metal):
    assert assetfeed_mood.metal_for(symbol) == metal


def test_reading_asks_for_seven_days_and_reports_dates(monkeypatch):
    calls = _mock_api(
        monkeypatch,
        _index_reply([41, 44, 47, 52, 55, 58, 61]),
        _mentions_reply([900, 950, 870, 300, 280, 910, 940]),
    )

    result = assetfeed_mood.mood("XAUUSD", "test-key")

    assert [url.rsplit("/", 1)[1] for url, _, _ in calls] == ["get_market_index", "get_chart_data"]
    assert calls[0][1] == {"class": "commodity", "identifier": "gold", "days": 7}
    assert calls[1][1] == {"class": "commodity", "identifier": "gold", "days": 7, "kind": "mentions"}
    assert all(h["Authorization"] == "Bearer test-key" for _, _, h in calls)

    index = result["sentiment_index"]
    assert len(index["series"]) == 7
    assert index["last_reading"]["date"] == _DAYS[-1]
    assert index["last_reading"]["value"] == 61
    assert index["last_reading"]["label"] == "Neutral"
    mentions = result["mentions_per_day"]
    assert mentions["last_reading"]["value"] == 940
    assert mentions["series"][0]["weekday"] == datetime.date.fromisoformat(_DAYS[0]).strftime("%A")


def test_null_days_stay_null_and_are_not_the_last_reading(monkeypatch):
    _mock_api(
        monkeypatch,
        _index_reply([41, 44, None, 52, 55, 58, None]),
        _mentions_reply([5, 4, 3, 2, 1, 6, 7]),
    )

    index = assetfeed_mood.mood("XAGUSD", "k")["sentiment_index"]

    assert [row["value"] for row in index["series"]] == [41, 44, None, 52, 55, 58, None]
    assert index["last_reading"]["date"] == _DAYS[-2]
    assert index["last_reading"]["value"] == 58
    assert "label" not in index["series"][-1]


def test_all_null_index_has_no_reading(monkeypatch):
    _mock_api(monkeypatch, _index_reply([None] * 7), _mentions_reply([1] * 7))

    result = assetfeed_mood.mood("XAUUSD", "k")

    assert result["sentiment_index"]["last_reading"] is None


def test_unsupported_symbol_makes_no_request(monkeypatch):
    calls = _mock_api(monkeypatch, _index_reply([50] * 7), _mentions_reply([1] * 7))

    assert "gold and silver only" in assetfeed_mood.mood("EURUSD", "k")
    assert calls == []


def test_one_failed_request_does_not_hide_the_other(monkeypatch):
    refused = httpx.Response(422, json={"success": False, "error": {"message": "no index data"}})
    _mock_api(monkeypatch, refused, _mentions_reply([1] * 7))

    result = assetfeed_mood.mood("XAGUSD", "k")

    assert result["sentiment_index"]["error"] == "AssetFeed returned HTTP 422: no index data"
    assert result["mentions_per_day"]["last_reading"]["value"] == 1


@pytest.mark.parametrize(
    "reply",
    [
        httpx.ConnectError("boom"),
        httpx.Response(401, text="nope"),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json={"success": True, "data": None}),
    ],
)
def test_bad_replies_become_messages(monkeypatch, reply):
    _mock_api(monkeypatch, reply, reply)

    result = assetfeed_mood.mood("XAUUSD", "secret-key")

    assert result["sentiment_index"]["error"]
    assert result["mentions_per_day"]["error"]
    assert "secret-key" not in str(result)


@pytest.mark.parametrize("key, registered", [("", False), ("k", True)])
def test_tool_is_registered_only_with_a_key(monkeypatch, key, registered):
    pytest.importorskip("mcp")
    import asyncio

    monkeypatch.setenv("ASSETFEED_API_KEY", key)
    monkeypatch.delitem(sys.modules, "mcp_server", raising=False)
    server = importlib.import_module("mcp_server")

    names = [tool.name for tool in asyncio.run(server.mcp.list_tools())]
    sys.modules.pop("mcp_server", None)

    assert ("mood_check" in names) is registered

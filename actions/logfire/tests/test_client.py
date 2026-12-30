import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from ellf_logfire import client as client_module
from ellf_logfire.client import LogfireClient, LogfireQueryError, parse_timestamp

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
END = START + timedelta(days=1)


def _row(i, seconds=None):
    timestamp = START + timedelta(seconds=i if seconds is None else seconds)
    return {"span_id": f"s{i}", "start_timestamp": timestamp.isoformat(), "text": "x"}


def _client(handler, **kwargs):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return LogfireClient("token", client=http, **kwargs)


def _server(rows, requests, inclusive):
    """A stand-in for the API that applies the time range and the limit."""

    def handler(request):
        body = json.loads(request.content)
        requests.append((request, body))
        since = parse_timestamp(body["min_timestamp"])
        until = parse_timestamp(body["max_timestamp"])
        data = []
        for row in rows:
            timestamp = parse_timestamp(row["start_timestamp"])
            after = timestamp >= since if inclusive else timestamp > since
            if after and timestamp <= until:
                data.append(row)
        return httpx.Response(200, json={"schema": {}, "data": data[: body["limit"]]})

    return handler


@pytest.fixture
def small_pages(monkeypatch):
    monkeypatch.setattr(client_module, "PAGE_SIZE", 4)


@pytest.mark.parametrize("inclusive", [True, False])
def test_paging_returns_every_row_once(small_pages, inclusive):
    # s3, s4 and s5 share a timestamp and are split across two pages
    rows = [_row(i, seconds=3 if i in (3, 4, 5) else i) for i in range(1, 12)]
    requests = []
    client = _client(_server(rows, requests, inclusive))
    result, truncated = client.query_all("SELECT 1", START, END)
    assert result == rows
    assert not truncated
    assert len(requests) > 2


def test_paging_stops_at_the_row_limit(small_pages):
    rows = [_row(i) for i in range(1, 12)]
    client = _client(_server(rows, [], True))
    assert client.query_all("SELECT 1", START, END, max_rows=6) == (rows[:6], True)
    assert client.query_all("SELECT 1", START, END, max_rows=11) == (rows, False)


def test_paging_stops_if_a_page_has_only_one_timestamp(small_pages):
    rows = [_row(i, seconds=1) for i in range(10)]
    client = _client(_server(rows, [], True))
    result, truncated = client.query_all("SELECT 1", START, END)
    assert result == rows[:4]
    assert truncated


@pytest.mark.parametrize(
    "rows,message",
    [
        ([{"text": "x"}], "span_id"),
        ([_row(1), _row(1)], "one row per span"),
        ([_row(2), _row(1)], "ORDER BY"),
    ],
)
def test_queries_that_cannot_be_paged_are_rejected(rows, message):
    client = _client(lambda _: httpx.Response(200, json={"data": rows}))
    with pytest.raises(LogfireQueryError, match=message):
        client.query_all("SELECT 1", START, END)


def test_the_request_matches_the_query_api():
    requests = []
    client = _client(_server([], requests, True), region="eu")
    client.query("SELECT 1", START, END, ["production"])
    request, body = requests[0]
    assert str(request.url) == "https://logfire-eu.pydantic.dev/v2/query"
    assert request.headers["Authorization"] == "Bearer token"
    assert body == {
        "sql": "SELECT 1",
        "min_timestamp": "2026-01-01T00:00:00+00:00",
        "max_timestamp": "2026-01-02T00:00:00+00:00",
        "limit": 10_000,
        "deployment_environment": ["production"],
    }


@pytest.mark.parametrize("status,message", [(401, "read token"), (422, "bad SQL")])
def test_errors_are_explained(status, message):
    client = _client(lambda _: httpx.Response(status, text="bad SQL"))
    with pytest.raises(LogfireQueryError, match=message):
        client.query("SELECT 1", START, END)


def test_short_rate_limits_are_retried(monkeypatch):
    waits = []
    monkeypatch.setattr(client_module.time, "sleep", waits.append)
    responses = [
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.Response(200, json={"data": [_row(1)]}),
    ]
    client = _client(lambda _: responses.pop(0))
    assert client.query("SELECT 1", START, END) == [_row(1)]
    assert waits == [2]


def test_long_rate_limits_are_not_retried(monkeypatch):
    monkeypatch.setattr(client_module.time, "sleep", lambda _: pytest.fail("waited"))
    client = _client(lambda _: httpx.Response(429, headers={"Retry-After": "3600"}))
    with pytest.raises(LogfireQueryError, match="3600 seconds"):
        client.query("SELECT 1", START, END)


def test_timestamps_without_a_timezone_are_utc():
    assert parse_timestamp("2026-01-01") == START
    assert parse_timestamp("2026-01-01T00:00:00Z") == START
    assert parse_timestamp("2026-01-01T02:00:00+02:00") == START

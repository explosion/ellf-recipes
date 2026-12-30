"""A small client for the Logfire Query API.

It doesn't import the Ellf SDK or Prodigy, so you can use and test it on its
own. For the API, see https://pydantic.dev/docs/logfire/manage/query-api/.
"""

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import httpx

#: The most rows the API returns for one request.
PAGE_SIZE = 10_000
#: Stop after this many rows, so a broad query doesn't run out of memory.
MAX_ROWS = 200_000
#: How often to retry when Logfire's rate limit is reached, and the longest
#: time to wait. An exhausted daily budget can take hours to refill.
MAX_RETRIES = 3
MAX_RETRY_SECONDS = 60

#: Read tokens only work in the region of their project.
REGIONS = {
    "us": "https://logfire-us.pydantic.dev/v2/query",
    "eu": "https://logfire-eu.pydantic.dev/v2/query",
}


class LogfireQueryError(RuntimeError):
    """The query failed, or its results can't be paged."""


def parse_timestamp(value: str) -> datetime:
    """Parse an ISO timestamp. Timestamps without a timezone are read as UTC."""
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


class LogfireClient:
    """Run SQL queries against a Logfire project.

    Args:
        read_token: A read token for the project.
        region: The region of the project, "us" or "eu".
        client: The HTTP client to use, e.g. with a mock transport in tests.
    """

    def __init__(
        self,
        read_token: str,
        region: str = "us",
        client: Optional[httpx.Client] = None,
    ) -> None:
        if region not in REGIONS:
            raise ValueError(f"Unknown region '{region}', use one of {list(REGIONS)}")
        self.url = REGIONS[region]
        self.region = region
        self._headers = {
            "Authorization": f"Bearer {read_token}",
            "Accept": "application/json",
        }
        self._client = client or httpx.Client(timeout=60.0)

    def query(
        self,
        sql: str,
        since: datetime,
        until: datetime,
        environments: Optional[Sequence[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Run the query once and return up to `PAGE_SIZE` rows."""
        body: Dict[str, Any] = {
            "sql": sql,
            "min_timestamp": since.isoformat(),
            "max_timestamp": until.isoformat(),
            # Without a limit, the API returns 100 rows
            "limit": PAGE_SIZE,
        }
        if environments:
            body["deployment_environment"] = list(environments)
        for attempt in range(MAX_RETRIES + 1):
            response = self._client.post(self.url, json=body, headers=self._headers)
            if response.status_code != 429:
                break
            retry_after = response.headers.get("Retry-After", "")
            wait = int(retry_after) if retry_after.isdigit() else 5
            if attempt == MAX_RETRIES or wait > MAX_RETRY_SECONDS:
                raise LogfireQueryError(
                    f"Logfire's rate limit was reached. Try again in {wait} seconds."
                )
            time.sleep(wait)
        if response.status_code == 401:
            raise LogfireQueryError(
                "Logfire rejected the token. Check that it's a read token and that "
                f"the project is in the '{self.region}' region."
            )
        if response.status_code >= 400:
            raise LogfireQueryError(
                f"Logfire returned an error ({response.status_code}): "
                f"{response.text[:800]}"
            )
        return list(response.json().get("data") or [])

    def query_all(
        self,
        sql: str,
        since: datetime,
        until: datetime,
        environments: Optional[Sequence[str]] = None,
        max_rows: int = MAX_ROWS,
    ) -> Tuple[List[Dict[str, Any]], bool]:
        """Run the query and page past the API's row limit.

        Each request starts at the timestamp of the last row, so the query has
        to return one row per span with its `span_id` and `start_timestamp`,
        ordered by `start_timestamp`. This is checked, because rows would
        otherwise be missing without an error.

        Returns:
            The rows, and whether there are more rows that weren't fetched. If
            there are, the rows only cover the start of the time range.
        """
        rows: List[Dict[str, Any]] = []
        seen: Set[str] = set()
        cursor = since
        while True:
            page = self.query(sql, cursor, until, environments)
            timestamps = _check_page(page)
            for row in page:
                if row["span_id"] not in seen:
                    seen.add(row["span_id"])
                    rows.append(row)
            if len(rows) > max_rows:
                return rows[:max_rows], True
            if len(page) < PAGE_SIZE:
                return rows, False
            # Several spans can share the last timestamp, and the API is
            # documented to return rows after `min_timestamp`. Go back by a
            # microsecond to fetch them all. Rows that were fetched already
            # are skipped above.
            next_cursor = timestamps[-1] - timedelta(microseconds=1)
            if next_cursor <= cursor:
                return rows, True
            cursor = next_cursor


def _check_page(page: List[Dict[str, Any]]) -> List[datetime]:
    """Check that the rows can be paged and return their timestamps."""
    if any(not r.get("span_id") or not r.get("start_timestamp") for r in page):
        raise LogfireQueryError(
            "The query has to return `span_id` and `start_timestamp` for every row."
        )
    if len({row["span_id"] for row in page}) < len(page):
        raise LogfireQueryError(
            "The query returned several rows with the same `span_id`. It has to "
            "return one row per span."
        )
    timestamps = [parse_timestamp(row["start_timestamp"]) for row in page]
    if any(a > b for a, b in zip(timestamps, timestamps[1:])):
        raise LogfireQueryError("Add `ORDER BY start_timestamp` to the query.")
    return timestamps

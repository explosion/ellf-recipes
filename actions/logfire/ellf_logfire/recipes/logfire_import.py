"""Action recipe that imports data from Logfire as an input asset.

The SQL query decides what an example is. It selects the spans or logs, returns
the text to annotate as `text` and any other columns to keep. The rest of the
recipe is the same for all queries.

Don't use ``from __future__ import annotations`` in this module. The recipe
schema builder reads the parameter annotations with ``inspect.signature`` and
expects the actual classes, like ``Output``, not strings.
"""

import json
from datetime import datetime, timezone
from typing import List, Literal, Optional

from ellf_recipes_sdk import (
    BoolProps,
    Input,
    IntProps,
    ListProps,
    Output,
    Secret,
    TextProps,
    action_recipe,
)

from ..client import LogfireClient, parse_timestamp
from ..examples import draw_sample, merge_duplicates, to_example

PREVIEW_EXAMPLES = 5


@action_recipe(
    title="Import from Logfire",
    # Recipe descriptions are limited to 255 characters. A longer description
    # isn't rejected before it's saved, so publishing fails with a 500 error.
    description=(
        "Query the spans and logs in a Pydantic Logfire project, draw a random "
        "sample and save it as an Input asset, ready to annotate."
    ),
    category="data",
    field_props={
        "query": TextProps(
            title="SQL query",
            description=(
                "Query on the `records` table that returns `span_id`, "
                "`start_timestamp` and `text`, ordered by `start_timestamp`. "
                "Other columns are added to each example's meta."
            ),
            placeholder=(
                "SELECT span_id, start_timestamp, message AS text "
                "FROM records ORDER BY start_timestamp"
            ),
        ),
        "since": TextProps(
            title="Start time",
            description="ISO timestamp, in UTC if it has no timezone.",
            placeholder="2026-01-01T00:00:00Z",
        ),
        "logfire_token": TextProps(
            title="Logfire read token",
            description="Read token for the project, stored as an Ellf secret.",
        ),
        "output": TextProps(
            title="Output asset",
            description="Name for the imported Input asset.",
        ),
        "until": TextProps(
            title="End time",
            description="ISO timestamp, in UTC if it has no timezone.",
            optional_title="Set an end time",
            placeholder="2026-01-08T00:00:00Z",
        ),
        "environment": ListProps(
            title="Deployment environments",
            description="Only import data from these environments.",
            optional_title="Filter by environment",
            placeholder="production, staging, ...",
        ),
        "region": TextProps(
            title="Logfire region",
            description="The region of the Logfire project.",
        ),
        "sample_size": IntProps(
            title="Sample size",
            description="Number of examples to draw at random. Use 0 to keep all.",
            min=0,
        ),
        "seed": IntProps(title="Random seed", min=0),
        "exclude": TextProps(
            title="Asset to exclude",
            description="Leave out texts that are already in this asset.",
            optional_title="Exclude the texts in another asset",
        ),
        "keep_duplicates": BoolProps(
            title="Keep duplicate texts",
            description="By default, each text is only imported once.",
        ),
        "preview": BoolProps(
            title="Preview only",
            description=(
                "Print the counts and a few examples to the job's log without "
                "creating the asset. Use this to check your query."
            ),
        ),
    },
)
def logfire_import(
    *,
    query: str,
    since: str,
    logfire_token: Secret,
    output: Output,
    until: Optional[str] = None,
    environment: Optional[List[str]] = None,
    region: Literal["us", "eu"] = "us",
    sample_size: int = 1000,
    seed: int = 0,
    exclude: Optional[Input[Literal["text"]]] = None,
    keep_duplicates: bool = False,
    preview: bool = False,
) -> None:
    """Import the results of a Logfire query as an input asset."""
    start = parse_timestamp(since)
    # Set the end time now, so it's the same for every page and is stored with
    # the asset.
    end = parse_timestamp(until) if until else datetime.now(timezone.utc)
    if start >= end:
        raise ValueError(f"The start time ({start}) has to be before the end ({end})")

    print(f"Querying Logfire from {start.isoformat()} to {end.isoformat()}")
    client = LogfireClient(logfire_token.value(), region=region)
    rows, truncated = client.query_all(query, start, end, environment)
    print(f"Rows: {len(rows)}")
    if truncated:
        print(
            "WARNING: There are more rows than the recipe can fetch, so the "
            "sample only covers the start of the time range. Use a shorter time "
            "range or a more specific query."
        )
    examples = [eg for eg in map(to_example, rows) if eg is not None]
    if len(examples) < len(rows):
        print(f"Rows without text: {len(rows) - len(examples)}")
    if not keep_duplicates:
        examples = merge_duplicates(examples)
        print(f"Different texts: {len(examples)}")
    exclude_texts = set()
    if exclude is not None:
        exclude_texts = {eg["text"] for eg in exclude.load() if eg.get("text")}
    sample = draw_sample(examples, sample_size, seed, exclude_texts)
    print(f"Examples in the sample: {len(sample)}")

    if preview:
        for example in sample[:PREVIEW_EXAMPLES]:
            print(json.dumps(example, ensure_ascii=False, indent=2))
        print("This is a preview, so no asset was created.")
        return
    if not sample:
        raise ValueError(
            "There's nothing to import. Check the query, the time range and the "
            "filters, and use the preview to see what the query returns."
        )
    count = output.write_jsonl(
        sample,
        subdir="logfire",
        # Store how the asset was created, so the import can be repeated
        meta={
            "source": "logfire",
            "region": region,
            "query": query,
            "since": start.isoformat(),
            "until": end.isoformat(),
            "environment": environment,
            "sample_size": sample_size,
            "seed": seed,
            "exclude": exclude.name if exclude is not None else None,
            "keep_duplicates": keep_duplicates,
            "rows": len(rows),
            "truncated": truncated,
        },
    )
    print(f"Created asset '{output.name}' with {count} examples")

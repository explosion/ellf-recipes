"""Convert query rows to examples and draw a sample.

Like the client, this doesn't import the Ellf SDK or Prodigy.
"""

import json
import random
from typing import Any, Collection, Dict, Iterable, List, Optional

Example = Dict[str, Any]


def to_example(row: Dict[str, Any]) -> Optional[Example]:
    """Convert a row to an example, or return None if it has no text.

    The `text` column is the text to annotate. All other columns are added to
    the example's `meta` under their own name, except for empty ones.
    """
    text = row.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    meta = {
        column: _parse_json(value)
        for column, value in row.items()
        if column != "text" and value is not None and value != ""
    }
    return {"text": text, "meta": meta}


def _parse_json(value: Any) -> Any:
    """Logfire returns nested attributes as JSON strings, so parse objects and
    lists. Other strings stay as they are, so an ID like "0123" isn't changed.
    """
    if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            pass
    return value


def merge_duplicates(examples: Iterable[Example]) -> List[Example]:
    """Keep the first example for each text, so nobody annotates the same text
    twice. If a text occurs more than once, `meta["copies"]` is the count."""
    first: Dict[str, Example] = {}
    counts: Dict[str, int] = {}
    for example in examples:
        text = example["text"]
        first.setdefault(text, example)
        counts[text] = counts.get(text, 0) + 1
    return [
        {**eg, "meta": {**eg["meta"], "copies": counts[text]}}
        if counts[text] > 1
        else eg
        for text, eg in first.items()
    ]


def draw_sample(
    examples: Iterable[Example],
    size: int,
    seed: int = 0,
    exclude_texts: Collection[str] = (),
) -> List[Example]:
    """Draw a random sample, or return all examples if `size` is 0."""
    pool = [eg for eg in examples if eg["text"] not in exclude_texts]
    if size <= 0 or size >= len(pool):
        return pool
    return random.Random(seed).sample(pool, size)

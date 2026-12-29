import json
import re
import uuid
from pathlib import Path

import pytest
from ellf_recipes_sdk import Input, Output, Secret

from ellf_logfire.recipes import logfire_import as recipe

PACKAGE_DIR = Path(__file__).resolve().parent.parent / "ellf_logfire"
QUERY = "SELECT span_id, start_timestamp, message AS text FROM records"


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    """Use a local directory as the cluster's storage, and record the assets
    instead of registering them."""
    created = {}
    monkeypatch.setenv("ELLF_BUILTIN_PATH_DATA", str(tmp_path))
    monkeypatch.setenv("PRODIGY_SECRET_LOGFIRE_TOKEN", "token")
    monkeypatch.setattr("ellf_recipes_sdk.sdk.output.Asset.exists", lambda name: False)
    monkeypatch.setattr(
        Output,
        "register",
        lambda self, subpath, *, meta, **kw: created.update(
            {self.name: (tmp_path / subpath, meta)}
        ),
    )
    return created


@pytest.fixture
def rows(monkeypatch):
    """The rows that Logfire returns."""
    rows = [
        {"span_id": f"s{i}", "start_timestamp": "2026-01-01T00:00:00Z", "text": text}
        for i, text in enumerate(["one", "two", "two", "", "three"])
    ]
    monkeypatch.setattr(
        recipe.LogfireClient, "query_all", lambda self, *args: (rows, False)
    )
    return rows


def _run(**kwargs):
    token = Secret(
        id=uuid.uuid4(),
        name="LOGFIRE_READ_TOKEN",
        cluster_id=uuid.uuid4(),
        _field_name="logfire_token",
    )
    recipe.logfire_import(
        query=QUERY,
        since="2026-01-01",
        logfire_token=token,
        output=Output(name="spans"),
        **{"until": "2026-01-02", **kwargs},
    )


def _read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]


def test_the_recipe_creates_an_asset(cluster, rows):
    _run()
    path, meta = cluster["spans"]
    assert [eg["text"] for eg in _read(path)] == ["one", "two", "three"]
    assert meta["query"] == QUERY
    assert meta["since"] == "2026-01-01T00:00:00+00:00"
    assert meta["until"] == "2026-01-02T00:00:00+00:00"
    assert meta["rows"] == 5
    assert "token" not in json.dumps(meta)


def test_duplicates_can_be_kept(cluster, rows):
    _run(keep_duplicates=True)
    assert len(_read(cluster["spans"][0])) == 4


def test_texts_in_another_asset_are_excluded(cluster, rows, monkeypatch):
    monkeypatch.setattr(Input, "load", lambda self: iter([{"text": "two"}]))
    ids = {"id": uuid.uuid4(), "cluster_id": uuid.uuid4()}
    other = Input(name="other", version="0.0.0", path="other.jsonl", meta={}, **ids)
    _run(exclude=other)
    path, meta = cluster["spans"]
    assert [eg["text"] for eg in _read(path)] == ["one", "three"]
    assert meta["exclude"] == "other"


def test_the_preview_does_not_create_an_asset(cluster, rows, capsys):
    _run(preview=True)
    assert not cluster
    assert '"text": "one"' in capsys.readouterr().out


def test_empty_results_are_an_error(cluster, rows):
    rows.clear()
    with pytest.raises(ValueError, match="nothing to import"):
        _run()
    assert not cluster


def test_the_start_has_to_be_before_the_end(cluster, rows):
    with pytest.raises(ValueError, match="before the end"):
        _run(until="2025-01-01")


def test_descriptions_fit_in_255_characters():
    """Longer descriptions make `ellf publish code` fail with a 500 error."""
    for path in PACKAGE_DIR.rglob("*.py"):
        source = path.read_text(encoding="utf8")
        for match in re.finditer(r'description=\(\s*((?:\s*"[^"]*"\s*)+)\)', source):
            text = "".join(re.findall(r'"([^"]*)"', match.group(1)))
            assert len(text) <= 255, f"{path.name}: {len(text)} characters"

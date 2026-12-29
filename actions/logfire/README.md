# Logfire import

This package contains a custom recipe that imports data from
[Pydantic Logfire](https://pydantic.dev/logfire) as an Ellf input asset. If
your application already sends its traces to Logfire, you can use it to
annotate what the application sees in production, for example the messages
users send to an LLM feature.

You write a SQL query that selects the text to annotate. The recipe runs it on
your cluster, removes duplicate texts, draws a random sample and saves it as an
asset you can select in any annotation recipe.

```
actions/logfire/
├── setup.py                            # standard custom recipe packaging
├── requirements.in                     # empty, the image includes everything
└── ellf_logfire/
    ├── recipes/logfire_import.py       # the action
    ├── client.py                       # Logfire Query API client with paging
    └── examples.py                     # converts rows to examples and samples
```

> **Important.** Traces can contain personal or confidential data. Everyone who
> can access the asset can read the imported texts, and the preview prints a
> few examples to the job's log. Only select the columns you need.

## Publish and run

```bash
cd actions/logfire
pip install -e .
ellf publish code .
```

The package version is read from `__version__` in `ellf_logfire/about.py`. To
publish a new version, increase it first, because publishing an existing
version fails.

The recipe needs a Logfire read token. You can create one in your Logfire
project's settings, under **Read tokens**. Then store it as a secret on your
cluster. The command asks for the value, so it doesn't end up in your shell
history.

```bash
ellf secrets create LOGFIRE_READ_TOKEN
```

Save your query to a file, for example `query.sql`. This one selects the spans
of an application that logs a question and an answer:

```sql
SELECT
    trace_id,
    span_id,
    start_timestamp,
    attributes->>'question' AS text,
    attributes->>'answer' AS answer
FROM records
WHERE span_name = 'answer question'
ORDER BY start_timestamp
```

Run it with `--preview` first, which prints the counts and a few examples
without creating an asset.

```bash
ellf actions create logfire_import \
    --name preview-questions \
    --query "$(cat query.sql)" \
    --since 2026-01-01T00:00:00Z \
    --until 2026-01-08T00:00:00Z \
    --logfire-token LOGFIRE_READ_TOKEN \
    --output.name questions \
    --preview
```

If the examples look right, use a new `--name` and remove `--preview` to create
the asset. You can also start the action in the web app, where the form is
based on the same arguments.

## Writing a query

The query runs on Logfire's
[`records` table](https://pydantic.dev/docs/logfire/manage/query-api/), which
has one row per span or log. It has to return these columns:

| Column | Description |
| --- | --- |
| `text` | The text to annotate. Rows without text are skipped. |
| `span_id` | The ID of the span. Each span can only be returned once. |
| `start_timestamp` | When the span started. The query has to be ordered by this column. |

All other columns are added to the example's `meta` under their own name, for
example a model's prediction to compare with the annotations. Nested attributes
that Logfire returns as JSON are parsed.

```json
{"text": "How do I reset my password?", "meta": {"trace_id": "...", "span_id": "...", "start_timestamp": "...", "answer": "..."}}
```

Don't filter by time in the query. The recipe applies `--since` and `--until`,
and uses the start time to fetch the results in pages. Don't add a `LIMIT`
either, because the sample would then only include the earliest rows.

## Arguments

| Argument | Description |
| --- | --- |
| `--query` | The SQL query. |
| `--since`, `--until` | The time range, as ISO timestamps. Without `--until`, the range ends when the action starts. |
| `--logfire-token` | The name of the secret with the read token. |
| `--output.name` | The name of the asset to create. It has to be new, because existing assets aren't overwritten. |
| `--environment` | Only import data from this deployment environment. Can be used more than once. |
| `--region` | The region of your Logfire project, `us` (default) or `eu`. |
| `--sample-size` | The number of examples to draw at random. The default is 1000, and 0 keeps all. |
| `--seed` | The random seed. The same data and seed give the same sample. |
| `--exclude` | An input asset with texts to leave out. Use this to import a second batch, or to keep evaluation data out of your training data. |
| `--keep-duplicates` | Import every row, even if the text is the same. By default, each text is imported once and `meta.copies` is the number of times it occurred. |
| `--preview` | Print the counts and a few examples without creating an asset. |

The query, time range, seed and other settings are stored in the asset's meta,
so you can see where the data came from and repeat the import.

## How it works

**Paging.** Logfire returns up to 10,000 rows per request. To fetch more, the
recipe repeats the query from the timestamp of the last row and skips the rows
it already has. This only works if the rows are ordered and have a unique ID,
so the recipe checks this and stops with an error if they don't.

**Sampling.** The recipe fetches all rows in the time range before it draws the
sample, so every text has the same chance of being selected. If you keep
duplicates, frequent texts are more likely to be selected.

**Storage.** The examples are saved as JSONL in `{__data__}/logfire/` on your
cluster.

## Develop locally

The recipes SDK and pytest are listed in `requirements-dev.in`, because the
cluster image already includes what the recipe needs. The tests don't need a
cluster, a Logfire account or Prodigy.

```bash
pip install -e .
pip install -r requirements-dev.in
python -m pytest tests -q
```

To see the form the recipe generates, use `ellf-dev preview`.

```bash
ellf-dev preview logfire_import
```

## Limitations

- The recipe fetches up to 200,000 rows. If there are more, it prints a warning
  and sets `truncated` in the asset's meta, because the sample then only covers
  the start of the time range. Use a shorter time range or a more specific
  query, or change `MAX_ROWS` in `client.py`.
- Logfire limits how much you can query per day. The recipe waits and retries
  if Logfire asks for up to a minute, and otherwise stops with an error.
- Only Logfire's hosted US and EU regions are supported. For a self-hosted
  instance, add its URL to `REGIONS` in `client.py` and to the `region`
  argument.

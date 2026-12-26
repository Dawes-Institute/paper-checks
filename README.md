# Paper Checks

Every public check on [Evidence Guide](https://evidence.guide), free to download. A check is one
project's test of one published paper: a statistical recomputation, a reproduction attempt, a citation
audit and more. Each one credits the project that ran it.

The registry is run by the Robyn Dawes Institute for the Improvement of Science. This repository holds
the downloads, the documentation of their format, and a small Python tool that checks and reads them.

## Download

Get the three files of the [newest release](https://github.com/Dawes-Institute/paper-checks/releases/latest)
into a folder of their own. No account is needed.

```sh
mkdir paper-checks-data && cd paper-checks-data
base=https://github.com/Dawes-Institute/paper-checks/releases/latest/download
curl -fLO "$base/manifest.json" -fLO "$base/checks.ndjson.gz" -fLO "$base/lifecycle.ndjson.gz"
cd ..
```

| File | What it holds |
| --- | --- |
| `checks.ndjson.gz` | Every check, one JSON object per line. Most people need only this one |
| `lifecycle.ndjson.gz` | When each check was published, corrected or withdrawn, by identifiers only |
| `manifest.json` | The release's totals, each source with its licence, and the other files' checksums |

For one paper at a time, use the [Checks API](https://evidence.guide/docs/checks) instead.

## Open it

With [DuckDB](https://duckdb.org), which doesn't load the whole file into memory:

```sql
SELECT fields->'work_identifiers'->0->>'value' AS paper,
       fields->'source_attribution'->0->>'source_name' AS source,
       fields->'source_attribution'->0->>'license_uri' AS licence
FROM read_json('paper-checks-data/checks.ndjson.gz', format = 'newline_delimited',
               columns = {publication_id: 'VARCHAR', fields: 'JSON'});
```

With Python, using the tool in this repository (Python 3.11 or later):

```sh
pip install git+https://github.com/Dawes-Institute/paper-checks
```

```python
from paper_checks_tools import check_release

release = check_release("paper-checks-data")  # checks every line first
for check in release.checks():
    paper = check["fields"]["work_identifiers"][0]["value"]
    source = check["fields"]["source_attribution"][0]["source_name"]
```

[docs/format.md](docs/format.md) describes every file and field. The [example](example) is a tiny
release about papers that don't exist.

## Before you use the data

- **A check is its source's assertion about one paper.** It isn't a verdict on the paper, and nobody
  here has confirmed it.
- **Counts across sources aren't error rates.** Some sources publish only the problems they found.
  Others publish every paper they looked at. A paper with no checks hasn't passed anything.
- **Checks get corrected and withdrawn.** A release is the registry on one day. Before you publish
  something built on an older download, look for later changes (see
  [Keeping up](docs/format.md#keeping-up)).

## Licences

Each source sets its own terms, and there is no single licence for the dataset. Every check carries its
source's credit and licence, and `manifest.json` lists them all. Quoted passages keep the terms of the
paper that they come from.

Some sources declare no licence. Their `license_uri` is `null`. We include their checks with credit and
a link, but we can't give you permission to reuse them, so ask the source.

What we made ourselves is open. The code is under the [Apache License 2.0](LICENSE). The JSON Schemas in
[`src/paper_checks_tools/schemas`](src/paper_checks_tools/schemas) and the example are dedicated to the
public domain under [CC0 1.0](src/paper_checks_tools/schemas/LICENSE). "Evidence Guide" and "Dawes
Institute" are the Institute's names, and the licences don't cover them.

**Are these your checks?** Open an issue to declare a licence, fix your credit, or have your checks left
out of the next release.

## Check your download

```sh
paper-checks check paper-checks-data --sha256 THE_SHA256_IN_THE_RELEASE_NOTES
```

```
Release 00000000-0000-4000-8000-000000000001-5 is whole and unchanged.
manifest.json SHA-256: …
2 checks from 2 sources:
  recompute: 1 (https://creativecommons.org/licenses/by/4.0/)
  scan: 1 (no licence declared)
```

This shows that the files are the ones we published and that every line fits the format. It doesn't show
that any check is right.

## Problems and changes

Open an issue for a bug or a gap in the format. If a check about your paper looks wrong, please use
[Evidence Guide](https://evidence.guide) instead, because the records aren't edited here. For a security
problem, see [SECURITY.md](SECURITY.md).

To work on the code:

```sh
uv sync
uv run pytest
uv run mypy
uv run ruff check .
```

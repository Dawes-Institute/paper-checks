# What's in a release

A release is a folder with exactly three files.

| File | What it holds | Schema |
| --- | --- | --- |
| `manifest.json` | What the release is, and the size and SHA-256 of the other two files | [manifest](../src/paper_checks_tools/schemas/manifest.schema.json) |
| `checks.ndjson.gz` | Every check that was public at that moment, one per line | [check](../src/paper_checks_tools/schemas/check.schema.json) |
| `lifecycle.ndjson.gz` | Every publication, correction and withdrawal that led there, one per line, by identifiers only | [lifecycle](../src/paper_checks_tools/schemas/lifecycle.schema.json) |

The registry is a numbered list of events. A release is the registry after event `upto`, and its id is
`<generation>-<upto>`. A release never changes. A newer one has a new id.

## A check

The parts most people want, in [the example](../example):

| Where | What |
| --- | --- |
| `fields.work_identifiers` | The paper: a DOI, a PubMed ID or both |
| `fields.source_attribution` | The credit to give, with `license_uri`. It's `null` if the source declares no licence |
| `fields.source_assertion.source_id` | The source. The first few SaneCite records don't have one |
| `fields.source_assertion.source_item_uri` | The source's own page or file for this check |
| `fields.source_assertion.fields` | What the source reported, as named and labelled values |
| `publication_id` | The check. It stays the same when the check is corrected |
| `publication_revision_id` | This version of it |
| `correction_notice` | When it replaced an earlier public version, and which one |

What a source reports differs from source to source, so there's no single "passed" or "failed" column.
Each value in `fields` has a `kind`:

| Kind | Value |
| --- | --- |
| `enum` | A code, like `no_flags_reported` |
| `text` | An identifier or version, as the source gave it. See below for DOIs |
| `flag` | `true` or `false` |
| `count` | A whole number |
| `date` | `YYYY-MM-DD` |
| `producer_text` | The source's own words, which may quote the paper. Escape them before you put them on a page |
| `items` | A list of rows, one per claim or test, described by `columns` |
| `image` | In a column only: the SHA-256 of a picture. The pictures aren't in the release |

Any value can be `null` when the source didn't report it.

A `text` value can be an older DOI that holds `(`, `)`, `;` or `%`, such as
`10.1016/s0140-6736(18)31788-4`. A `%3c` in one is what the source wrote. The release doesn't say
whether it stands for `<` or is part of the DOI, so check the source's own documentation before you
decode it, and encode the value before you put it in a link.

A few keys always say `not_asserted` or `not_verified`, such as `whole_paper_result`. They're there so
that nobody has to guess: the registry passes on what the source said and doesn't judge the paper.

## Keeping up

`lifecycle.ndjson.gz` in the newest release tells you what happened to checks you downloaded earlier.
Check both releases, then ask the new one for the events after the older one:

```python
from paper_checks_tools import check_release

old = check_release("releases/old")
new = check_release("releases/new", sha256="…")  # the digest published with it
for event in new.changes_since(old):
    if event["event_kind"] != "initial":
        print(event["event_kind"], event["publication_id"])
```

`changes_since` compares the two histories line by line. It raises `ReleaseError` if the older one isn't
the start of the newer one, for example because the `generation` differs. In that case, start again from
the new release. Withdrawn checks disappear from newer releases, but nobody can remove them from a copy
you already have, so please drop them yourself.

## What the validator checks

- The folder holds exactly the three files, and each data file has the manifest's size and SHA-256 and is
  one whole gzip stream.
- With `sha256`, the manifest is the published one. The digest is taken from the same bytes that are
  then checked.
- Every line matches its schema and is in canonical form: compact JSON in UTF-8 with sorted keys.
- The lifecycle can be replayed from event 1, and it ends where the manifest says. No two events share an
  id, and every published version has its own.
- The checks are exactly the ones left at the end of it, each at its current version, in order.
- Within a check, the credit belongs to its source, the paper is the one that the source checked and has
  at most one DOI and one PubMed ID, and each value fits its kind.
- The manifest's list of sources matches the checks. It has each credit's name and text without spaces
  at the ends, which a check may have.

## What it doesn't check

These rest on the registry that wrote the release:

- That a `correction_notice` names the version it really replaced, and its time. The validator checks
  the notice's form, but doesn't compare it with the lifecycle. To see what replaced what, use
  `prior_revision_id` in `lifecycle.ndjson.gz`.
- That a source said what its check says, or that its licence is the right one.
- That text is safe to show. Names, addresses and quotes can hold any character, so escape them for
  the place you put them. The `paper-checks` command does that for the terminal.

## Limits

Data files are read as streams, with limits on their size, unpacked size and number of lines. Checking
still keeps identifiers for each check, so memory grows with the lifecycle: about 0.5 GB for each
million events, and about 1 GB at the default limit of two million. Pass your own `Limits` to accept
less or more.

`Release.checks()` and `Release.changes_since()` test the file's digest again before the first line, so
a file that was swapped after the check is refused. If a file is written to while it's being read, they
raise `ReleaseError` at the end, so finish the loop before you rely on what it gave you. If you open the
files with other tools, keep them somewhere that nobody else can write to.

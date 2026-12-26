"""The rules a check follows that a JSON Schema can't state."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

Json = dict[str, Any]

MAX_COUNT = 9_999_999
MAX_ROWS = 200
MAX_STATEMENT_BYTES = 4096

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DOI = re.compile(r"10\.[0-9]{4,9}/\S+")
_PMID = re.compile(r"[1-9][0-9]{0,11}")
_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
# ( ) ; and % are for older DOIs, such as Wiley's SICI ones with %3c escapes.
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+();%-]{0,255}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


class RuleError(ValueError):
    """A check breaks one of the format's rules; the message says which."""


def _need(condition: object, message: str) -> None:
    if not condition:
        raise RuleError(message)


def _plain(value: str, limit: int, what: str) -> None:
    """One line of plain text: not blank, no control characters, no angle brackets."""
    fits = value.strip() and len(value.encode()) <= limit and not _CONTROL.search(value)
    _need(fits and "<" not in value and ">" not in value, f"{what} is not a line of plain text")


def _time(value: str, what: str) -> datetime:
    _need(_TIME.fullmatch(value) and not value.endswith("-00:00"), f"{what} is not a time")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise RuleError(f"{what} is not a time") from None
    canonical = parsed.isoformat().replace("+00:00", "Z")
    _need(canonical == value, f"{what} is not in its canonical form")
    return parsed


def uuids(values: Iterable[str]) -> None:
    """Random (version 4) UUIDs in their usual spelling, no two the same."""
    found = list(values)
    for value in found:
        try:
            parsed = UUID(value)
        except ValueError:
            raise RuleError(f"{value!r} is not a UUID") from None
        _need(parsed.version == 4 and str(parsed) == value, f"{value!r} is not a version 4 UUID")
    _need(len(set(found)) == len(found), "two of its identifiers are the same")


def _identifiers(papers: list[Json], what: str) -> None:
    for paper in papers:
        scheme, value = paper["scheme"], paper["value"]
        if scheme == "doi":
            good = _DOI.fullmatch(value) and value == value.lower()
            good = good and len(value.encode()) <= 2048 and not _CONTROL.search(value)
        else:
            good = _PMID.fullmatch(value)
        _need(good, f"{what} has an identifier that is not in its canonical form: {value!r}")


def _checked_identifiers(papers: list[Json]) -> None:
    _identifiers(papers, "the checked paper")
    keys = [(paper["scheme"], paper["value"]) for paper in papers]
    _need(keys == sorted(set(keys)), "the checked paper's identifiers are repeated or out of order")
    one_each = len({scheme for scheme, _ in keys}) == len(keys)
    _need(one_each, "the checked paper has two identifiers of the same kind")


def _day(value: str) -> bool:
    """A day that exists, as YYYY-MM-DD."""
    try:
        return _DATE.fullmatch(value) is not None and bool(date.fromisoformat(value))
    except ValueError:
        return False


_KINDS: dict[str, Callable[[Any], object]] = {
    "flag": lambda value: type(value) is bool,
    "count": lambda value: type(value) is int and 0 <= value <= MAX_COUNT,
    "date": lambda value: type(value) is str and _day(value),
    "enum": lambda value: type(value) is str and _CODE.fullmatch(value),
    "text": lambda value: type(value) is str and _TOKEN.fullmatch(value),
    "image": lambda value: type(value) is str and _DIGEST.fullmatch(value),
    "producer_text": lambda value: (
        type(value) is str
        and value.strip()
        and len(value.encode()) <= MAX_STATEMENT_BYTES
        and not _CONTROL.search(value)
    ),
}


def _cells(field: Json) -> Iterator[tuple[str, Any]]:
    """Each kind and value a field shows: its own, or every cell of its rows."""
    if field["kind"] != "items":
        _need("columns" not in field, f"field {field['name']!r} has columns but is not a list")
        yield field["kind"], field["value"]
        return
    columns, rows = field.get("columns", ()), field["value"]
    _need(columns, f"field {field['name']!r} is a list without columns")
    names = [column["name"] for column in columns]
    _need(len(set(names)) == len(names), f"field {field['name']!r} repeats a column")
    if rows is None:
        return
    fits = type(rows) is list and len(rows) <= MAX_ROWS
    _need(fits, f"field {field['name']!r} is not a list of at most {MAX_ROWS} rows")
    for row in rows:
        _need(set(row) == set(names), f"field {field['name']!r} has a row without its columns")
        for column in columns:
            yield column["kind"], row[column["name"]]


def _producer_text(field: Json) -> bool:
    kinds = [column["kind"] for column in field.get("columns", ())] or [field["kind"]]
    return "producer_text" in kinds


def _source_assertion(assertion: Json) -> None:
    names = [field["name"] for field in assertion["fields"]]
    _need(len(set(names)) == len(names), "two fields have the same name")
    for field in assertion["fields"]:
        for kind, value in _cells(field):
            good = value is None or _KINDS[kind](value)
            _need(good, f"field {field['name']!r} has a value that is not a {kind}")
    text = any(_producer_text(field) for field in assertion["fields"])
    _need(text == assertion["producer_text_included"], "producer_text_included is wrong")
    allowed = assertion["credit_scope"] == "selected_metadata_and_producer_statement"
    _need(not text or allowed, "it carries the producer's words outside its credit's scope")
    if "check_description" in assertion:
        _plain(assertion["check_description"], 2400, "check_description")


def check_rules(check: Json) -> None:
    """Hold a check that matches its schema to the rules between its values."""
    uuids(
        check[key] for key in ("publication_id", "publication_revision_id", "publication_event_id")
    )
    _plain(check["policy_version"], 100, "policy_version")
    fields = check["fields"]
    assertion, credit = fields["source_assertion"], fields["source_attribution"][0]
    _checked_identifiers(fields["work_identifiers"])
    same = fields["work_identifiers"] == assertion["checked_work_identifiers"]
    _need(same, "the source's assertion is about another paper")
    _plain(credit["source_name"], 200, "source_name")
    _plain(credit["credit_text"], 1000, "credit_text")
    _plain(credit["modification_notice"], 1000, "modification_notice")
    for name in ("source_uri", "license_uri"):
        # The registry's summaries drop such an address, which would hide a declared licence.
        _need(not re.search(r"\s", credit[name] or ""), f"{name} has a space in it")
    if assertion["schema_version"] == "source-assertion/2":
        _source_assertion(assertion)
        expected = (assertion["source_name"], assertion["source_uri"], assertion["credit_scope"])
    else:
        _identifiers(assertion["cited_work_identifiers"], "a cited paper")
        _time(assertion["capture"]["observed_at"], "observed_at")
        expected = ("SaneCite", "https://sanecite.com/data", "selected_metadata_only")
        cc_by = "https://creativecommons.org/licenses/by/4.0/"
        _need(credit["license_uri"] == cc_by, "the credit is not the source's")
    found = (credit["source_name"], credit["source_uri"], credit["scope"])
    _need(found == expected, "the credit is not the source's")
    same = check["identifier_association"] == assertion["identifier_association"]
    _need(same, "identifier_association is not the source's")
    if notice := check.get("correction_notice"):
        prior = notice["supersedes_publication_revision_id"]
        uuids([prior, check["publication_id"], check["publication_event_id"]])
        _need(prior != check["publication_revision_id"], "the check corrects itself")
        offset = _time(notice["corrected_at"], "corrected_at").utcoffset()
        _need(offset == timedelta(0), "corrected_at is not in UTC")

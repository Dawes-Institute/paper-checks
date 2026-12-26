"""A small release about fictional papers. `python tests/synthetic.py` writes example/."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

Json = dict[str, Any]

GENERATION = "00000000-0000-4000-8000-000000000001"
POLICY = {"policy_version": "example/1", "policy_fingerprint": "0" * 64}
CC_BY = "https://creativecommons.org/licenses/by/4.0/"
NAMES = ("checks.ndjson.gz", "lifecycle.ndjson.gz")


def number(value: int) -> str:
    """A made-up version 4 UUID that is easy to tell apart."""
    return str(UUID(f"00000000-0000-4000-8000-{value:012d}"))


def field(name: str, kind: str, value: Any, columns: list[Json] | None = None) -> Json:
    body = {"name": name, "label": name.replace("_", " ").capitalize(), "kind": kind}
    return {**body, "value": value, **({"columns": columns} if columns else {})}


def assertion(source: str, paper: list[Json], fields: list[Json], *, text: bool) -> Json:
    return {
        "schema_version": "source-assertion/2",
        "source_id": source,
        "definition_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "source_name": f"Fictional {source.title()}",
        "source_uri": f"https://{source}.example.org/",
        "credit_scope": (
            "selected_metadata_and_producer_statement" if text else "selected_metadata_only"
        ),
        "assertion_kind": "fictional_check",
        "checked_work_identifiers": paper,
        "source_item_uri": f"https://{source}.example.org/items/1",
        "fields": fields,
        "source_authenticity": "not_verified",
        "identifier_association": "source_reported",
        "identifier_mapping_verification": "not_asserted",
        "reading_state": "machine_pending_human_review",
        "scientific_review": "not_asserted",
        "whole_paper_result": "not_asserted",
        "producer_text_included": text,
    }


def check(sequence: int, publication: int, revision: int, said: Json, licence: str | None) -> Json:
    return {
        "schema_version": "approved-public-identifiers/3",
        "public_sequence": sequence,
        "publication_id": number(publication),
        "publication_revision_id": number(revision),
        "publication_event_id": number(300 + sequence),
        **POLICY,
        "fields": {
            "work_identifiers": said["checked_work_identifiers"],
            "source_attribution": [
                {
                    "source_name": said["source_name"],
                    "source_uri": said["source_uri"],
                    "license_uri": licence,
                    "credit_text": f"{said['source_name']}, an example that checks no real paper",
                    "modification_notice": "Written for this example",
                    "scope": said["credit_scope"],
                }
            ],
            "source_assertion": said,
        },
        "moderation_status": "approved",
        "identifier_association": said["identifier_association"],
        "identifier_mapping_verification": "not_asserted",
    }


def doi(suffix: str) -> Json:
    return {"scheme": "doi", "value": f"10.5555/{suffix}"}


def _checks() -> list[Json]:
    columns = [
        {"name": "claim", "label": "Claim", "kind": "producer_text"},
        {"name": "result", "label": "Result", "kind": "enum"},
        {"name": "picture", "label": "Picture", "kind": "image"},
    ]
    rows = [
        {"claim": "The fictional effect is 0.42.", "result": "reproduced", "picture": None},
        {"claim": "It holds in März, p < .05.", "result": "not_tested", "picture": "a" * 64},
    ]
    recompute = assertion(
        "recompute",
        [doi("example.one")],
        [
            field("claims", "items", rows, columns),
            field("summary", "producer_text", "One of two claims was tested."),
            field("tests_run", "count", 1),
            field("checked_on", "date", "2026-12-01"),
        ],
        text=True,
    )
    recompute["check_description"] = "Re-runs a paper's analysis from its shared data."
    scan = assertion(
        "scan",
        [doi("example.two")],
        [
            field("outcome", "enum", "no_flags_reported"),
            field("complete", "flag", True),
            field("run", "text", "run/7"),
            field("note", "text", None),
        ],
        text=False,
    )
    scan["identifier_association"] = "registry_matched_from_source_description"
    scan["reading_state"] = "human_assessment_pending_review"
    corrected = check(5, 101, 205, recompute, CC_BY)
    corrected["correction_notice"] = {
        "corrected_at": "2026-12-02T03:04:05.000600Z",
        "supersedes_publication_revision_id": number(201),
    }
    return [check(2, 102, 202, scan, None), corrected]


def _event(sequence: int, kind: str, publication: int, revision: int, prior: int | None) -> Json:
    return {
        "public_sequence": sequence,
        "event_kind": kind,
        "publication_id": number(publication),
        "publication_revision_id": number(revision),
        "publication_event_id": number(300 + sequence),
        "prior_revision_id": None if prior is None else number(prior),
    }


CHECKS = _checks()
# The first check is corrected, and the third is withdrawn.
EVENTS = [
    _event(1, "initial", 101, 201, None),
    _event(2, "initial", 102, 202, None),
    _event(3, "initial", 103, 203, None),
    _event(4, "withdrawn", 103, 203, None),
    _event(5, "revision", 101, 205, 201),
]


def packed(lines: list[Json]) -> bytes:
    text = "".join(
        json.dumps(line, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"
        for line in lines
    )
    return gzip.compress(text.encode(), mtime=0)


def _sources(checks: list[Json]) -> list[Json]:
    found: dict[str, Json] = {}
    for item in checks:
        try:
            credit = item["fields"]["source_attribution"][0]
            # The first SaneCite records don't name their source.
            key = item["fields"]["source_assertion"].get("source_id", "sanecite")
            names = ("source_name", "source_uri", "license_uri", "credit_text")
            listed = {name: credit[name] for name in names}
            for name in ("source_name", "credit_text"):  # The registry trims these two here.
                listed[name] = listed[name].strip()
        except (KeyError, TypeError, IndexError, AttributeError):
            continue
        new = {"source_key": key, "source_id": key, "records": 0, "credits": []}
        entry = found.setdefault(str(key), new)
        entry["records"] += 1
        if listed not in entry["credits"]:
            entry["credits"].append(listed)
            entry["credits"].sort(key=lambda each: [str(value or "") for value in each.values()])
    return [found[key] for key in sorted(found)]


def manifest(checks: list[Json], events: list[Json], contents: tuple[bytes, bytes]) -> Json:
    schemas = ("approved-public-identifiers/3", "paper-checks-bulk-lifecycle/1")
    return {
        "schema_version": "paper-checks-bulk-release/1",
        "release_id": f"{GENERATION}-{len(events)}",
        "generation": GENERATION,
        "upto": len(events),
        "head_event_id": number(300 + len(events)),
        "approved_count": len(checks),
        **POLICY,
        "files": [
            {
                "name": name,
                "sha256": hashlib.sha256(content).hexdigest(),
                "bytes": len(content),
                "lines": len(lines),
                "line_schema": schema,
            }
            for name, content, lines, schema in zip(
                NAMES, contents, (checks, events), schemas, strict=True
            )
        ],
        "sources": _sources(checks),
        "not_included": ["Everything real: this release is an example about fictional papers"],
        "notices": ["Each check is its source's assertion about one paper, not a verdict on it."],
    }


def write_release(
    folder: Path, checks: list[Json] | None = None, events: list[Json] | None = None
) -> Path:
    checks = CHECKS if checks is None else checks
    events = EVENTS if events is None else events
    folder.mkdir(parents=True, exist_ok=True)
    contents = (packed(checks), packed(events))
    for name, content in zip(NAMES, contents, strict=True):
        (folder / name).write_bytes(content)
    body = json.dumps(manifest(checks, events, contents), indent=2, sort_keys=True) + "\n"
    (folder / "manifest.json").write_bytes(body.encode())
    return folder


if __name__ == "__main__":
    write_release(Path(__file__).parents[1] / "example")

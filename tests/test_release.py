"""What `check_release` accepts and refuses, on the synthetic release."""

from __future__ import annotations

import copy
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from synthetic import CHECKS, EVENTS, GENERATION, NAMES, field, number, write_release

from paper_checks_tools import (
    Limits,
    ReleaseError,
    check_release,
)
from paper_checks_tools import release as release_module
from paper_checks_tools.cli import main

EXAMPLE = Path(__file__).parents[1] / "example"
CHECKS_FILE, LIFECYCLE_FILE = NAMES


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return write_release(tmp_path / "release")


def test_a_whole_release_passes(folder: Path) -> None:
    release = check_release(folder)
    assert release.manifest == json.loads((folder / "manifest.json").read_text())
    assert release.sha256 == hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()
    assert list(release.checks()) == CHECKS


def test_the_committed_example_is_the_one_the_tests_write(folder: Path) -> None:
    check_release(EXAMPLE)
    # Python versions compress differently, so this compares the lines and not the files.
    for name in NAMES:
        written = [gzip.decompress((path / name).read_bytes()) for path in (EXAMPLE, folder)]
        assert written[0] == written[1]


def _older() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The synthetic registry after its third event."""
    first = {**CHECKS[1], "public_sequence": 1, "publication_revision_id": number(201)}
    first["publication_event_id"] = number(301)
    del first["correction_notice"]
    third = {**CHECKS[0], "public_sequence": 3, "publication_id": number(103)}
    third.update(publication_revision_id=number(203), publication_event_id=number(303))
    return [first, CHECKS[0], third], EVENTS[:3]


def test_changes_since_an_older_release(tmp_path: Path, folder: Path) -> None:
    release = check_release(folder)
    older = check_release(write_release(tmp_path / "older", *_older()))
    kinds = [
        (event["event_kind"], event["publication_id"]) for event in release.changes_since(older)
    ]
    assert kinds == [("withdrawn", number(103)), ("revision", number(101))]
    assert list(release.changes_since(release)) == []
    with pytest.raises(ReleaseError, match="newer than this one"):
        next(older.changes_since(release))


def test_changes_since_needs_the_same_history(
    tmp_path: Path, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last event is the same, but one before it isn't."""
    release = check_release(folder)
    checks, events = copy.deepcopy(_older())
    checks[1]["publication_event_id"] = events[1]["publication_event_id"] = number(9)
    other = check_release(write_release(tmp_path / "other", checks, events))
    with pytest.raises(ReleaseError, match="not an earlier state"):
        next(release.changes_since(other))
    monkeypatch.setattr("synthetic.GENERATION", number(2))
    elsewhere = check_release(write_release(tmp_path / "elsewhere", *_older()))
    with pytest.raises(ReleaseError, match="another generation"):
        next(release.changes_since(elsewhere))


def test_changing_the_manifest_you_were_given_changes_no_read(folder: Path) -> None:
    release = check_release(folder)
    given = release.manifest
    write_release(folder, edited(0, lambda c: credit(c).update(modification_notice="Other")))
    given["files"] = check_release(folder).manifest["files"]
    given["generation"] = number(2)
    assert release.manifest["generation"] == GENERATION
    with pytest.raises(ReleaseError, match="does not match the manifest"):
        next(release.checks())


def test_a_paper_can_have_two_identifiers(tmp_path: Path) -> None:
    checks = edited(0, _two_identifiers)
    assert list(check_release(write_release(tmp_path / "release", checks)).checks()) == checks


@pytest.mark.parametrize(
    ("value", "fits"),
    [
        ("10.1016/s0140-6736(97)11096-0", True),
        ("10.1016/s0140-6736(18)31788-4", True),
        ("10.1002/(sici)1098-2396(199905)32:2%3c141::aid-syn8%3e3.0.co;2-r", True),
        ("a" * 256, True),
        ("10.1002/(sici)1098-1136(199602)16:2<93::aid-glia1>3.0.co;2-b", False),
        ("10.1016/s0140 6736", False),
        ('10.1016/"x"', False),
        ("10.1016/'x'", False),
        ("10.1016/x#y", False),
        ("%3c10.1016/x", False),
        ("(10.1016/x)", False),
        (";10.1016/x", False),
        ("10.1016/x\n", False),
        ("a" * 257, False),
    ],
)
def test_a_text_value_may_be_an_older_doi(tmp_path: Path, value: str, fits: bool) -> None:
    """The registry's own rule for text, both alone and in a list's column."""

    def alone(check: dict[str, Any]) -> None:
        said(check)["fields"].append(field("notice_doi", "text", value))

    def listed(check: dict[str, Any]) -> None:
        columns = [{"name": "doi", "label": "DOI", "kind": "text"}]
        said(check)["fields"].append(field("papers", "items", [{"doi": value}], columns))

    for number_, change in enumerate((alone, listed)):
        checks = edited(0, change)
        folder = write_release(tmp_path / str(number_), checks)
        if fits:
            assert list(check_release(folder).checks()) == checks
        else:
            with pytest.raises(ReleaseError, match="not a text"):
                check_release(folder)


def test_an_early_sanecite_record_counts_as_sanecites(tmp_path: Path) -> None:
    """The first records have a format of their own, without a source_id."""

    def early(check: dict[str, Any]) -> None:
        paper = [{"scheme": "doi", "value": "10.5555/example.two"}]
        check["fields"]["source_assertion"] = {
            "schema_version": "sanecite-source-assertion/1",
            "source_name": "SaneCite",
            "source_uri": "https://sanecite.com/data/phase2/flags_by_paper.csv",
            "assertion_kind": "source_reported_substantive_support_to_retracted_work",
            "scope": "corrected_lists_aggregate_only",
            "support_count": 2,
            "mentioned_in_passing_count": 1,
            "checked_work_identifiers": paper,
            "cited_work_identifiers": [{"scheme": "doi", "value": "10.5555/example.cited"}],
            "capture": {
                "sha256": "b" * 64,
                "byte_length": 227,
                "scope": "retained_capture",
                "observed_at": "2026-11-14T00:00:00Z",
                "basis": "source_reported",
            },
            "upstream_release_status": "not_reported",
            "upstream_release_version": None,
            "source_authenticity": "not_verified",
            "identifier_association": "source_reported",
            "identifier_mapping_verification": "not_asserted",
            "temporal_basis": "not_reported",
            "reading_state": "machine_pending_human_review",
            "reference_list_completeness": "not_asserted",
            "whole_paper_result": "not_asserted",
            "quotation_content_included": False,
        }
        check["identifier_association"] = "source_reported"
        credit(check).update(
            source_name="SaneCite",
            source_uri="https://sanecite.com/data",
            license_uri="https://creativecommons.org/licenses/by/4.0/",
        )

    release = check_release(write_release(tmp_path / "release", edited(0, early)))
    source = release.manifest["sources"][1]
    assert (source["source_key"], source["source_id"]) == ("sanecite", "sanecite")
    changed = release.manifest
    changed["sources"][1]["source_id"] = None
    text = json.dumps(changed, indent=2, sort_keys=True) + "\n"
    (tmp_path / "release" / "manifest.json").write_bytes(text.encode())
    with pytest.raises(ReleaseError, match="schema at sources"):
        check_release(tmp_path / "release")


def test_a_manifest_trims_credits_and_a_check_does_not(tmp_path: Path) -> None:
    checks = edited(0, lambda c: credit(c).update(credit_text=" A credit "))
    release = check_release(write_release(tmp_path / "release", checks))
    assert release.manifest["sources"][1]["credits"][0]["credit_text"] == "A credit"
    assert credit(next(release.checks()))["credit_text"] == " A credit "


def test_a_file_that_grows_during_the_read_is_refused(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty gzip members add no lines, so only a limit on the packed bytes stops them."""
    release = check_release(folder)
    real = release_module._sha256

    def growing(handle: Any, size: int) -> str:
        digest = real(handle, size)
        with (folder / CHECKS_FILE).open("ab") as more:
            more.write(gzip.compress(b"") * 100_000)
        return digest

    monkeypatch.setattr("paper_checks_tools.release._sha256", growing)
    with pytest.raises(ReleaseError, match="changed while it was read"):
        list(release.checks())


def test_a_file_swapped_after_the_check_is_not_read(folder: Path) -> None:
    release = check_release(folder)
    write_release(folder, edited(0, lambda c: credit(c).update(modification_notice="Other")))
    with pytest.raises(ReleaseError, match="does not match the manifest"):
        next(release.checks())


def test_a_file_written_to_during_the_read_is_refused(folder: Path) -> None:
    release = check_release(folder)
    checks = release.checks()
    next(checks)
    os.utime(folder / CHECKS_FILE, (1, 1))
    with pytest.raises(ReleaseError, match="changed while it was read"):
        list(checks)


def test_a_rewrite_that_file_times_miss_is_refused(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lines come from other bytes than the ones that were hashed first."""
    release = check_release(folder)
    other = write_release(
        folder.parent / "other",
        edited(0, lambda c: credit(c).update(modification_notice="Other")),
    )
    monkeypatch.setattr("paper_checks_tools.release._version", lambda _: (0, 0, 0))
    real = release_module._sha256

    def swapping(handle: Any, size: int) -> str:
        digest = real(handle, size)
        if size == (folder / CHECKS_FILE).stat().st_size:
            (folder / CHECKS_FILE).write_bytes((other / CHECKS_FILE).read_bytes())
        return digest

    monkeypatch.setattr("paper_checks_tools.release._sha256", swapping)
    with pytest.raises(ReleaseError, match="changed while it was read"):
        list(release.checks())
    write_release(folder)
    with pytest.raises(ReleaseError, match="changed while it was read"):
        check_release(folder)


@pytest.mark.parametrize(
    "ids",
    [
        {"publication_revision_id": number(103)},
        {"publication_revision_id": "00000000-0000-0000-0000-000000000000"},
        {"publication_id": "00000000-0000-1000-8000-000000000103"},
        {"publication_revision_id": number(303)},
    ],
)
def test_a_withdrawn_check_keeps_the_rules_for_identifiers(
    tmp_path: Path, ids: dict[str, str]
) -> None:
    events = [*EVENTS[:2], *({**event, **ids} for event in EVENTS[2:4]), EVENTS[4]]
    with pytest.raises(ReleaseError, match="line 3: .*(version 4|the same)"):
        check_release(write_release(tmp_path / "release", CHECKS, events))


@pytest.mark.parametrize("damage", [b"{}\n", b"[]\n", b"\xff\n", b'{"a":\n', b"[" * 9999 + b"\n"])
def test_a_line_swapped_after_the_digest_is_a_release_error(
    tmp_path: Path, folder: Path, monkeypatch: pytest.MonkeyPatch, damage: bytes
) -> None:
    """The file is changed between the digest and the reading of its lines."""
    release = check_release(folder)
    older = check_release(write_release(tmp_path / "older", *_older()))
    real = release_module._lines

    def swapped(file: Any, entry: dict[str, Any], limit: int) -> Iterator[bytes]:
        lines = list(real(file, entry, limit))
        if entry["name"] == CHECKS_FILE:
            return iter([damage[:-1]])
        return iter(lines if len(lines) == 3 else [*lines[:3], damage[:-1]])

    monkeypatch.setattr("paper_checks_tools.release._lines", swapped)
    with pytest.raises(ReleaseError, match="line 4"):
        next(release.changes_since(older))
    if damage not in (b"{}\n", b"[]\n"):  # Those two are JSON, so only the digest tells.
        with pytest.raises(ReleaseError, match="changed while it was read"):
            next(release.checks())


def test_the_published_digest_covers_the_bytes_that_are_checked(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manifest swapped in after the first read can't borrow the published one's digest."""
    published = check_release(folder).sha256
    other = write_release(folder.parent / "other", [CHECKS[0]], EVENTS[1:2])
    opened: list[str] = []
    real = os.open

    def swapping(path: Any, *arguments: Any, **options: Any) -> int:
        opened.append(Path(path).name)
        descriptor = real(path, *arguments, **options)
        if Path(path) == folder / "manifest.json":
            os.replace(other / "manifest.json", folder / "manifest.json")
        return descriptor

    monkeypatch.setattr(os, "open", swapping)
    assert check_release(folder, sha256=published).sha256 == published
    assert opened.count("manifest.json") == 1
    monkeypatch.undo()
    with pytest.raises(ReleaseError, match="not the published one"):
        check_release(folder, sha256=published)


def edited(index: int, change: Callable[[dict[str, Any]], object]) -> list[dict[str, Any]]:
    checks = copy.deepcopy(CHECKS)
    change(checks[index])
    return checks


def said(check: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = check["fields"]["source_assertion"]
    return found


def credit(check: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = check["fields"]["source_attribution"][0]
    return found


def _papers(check: dict[str, Any], *identifiers: tuple[str, str]) -> None:
    paper = [{"scheme": scheme, "value": value} for scheme, value in identifiers]
    check["fields"]["work_identifiers"] = paper
    said(check)["checked_work_identifiers"] = paper


def _two_identifiers(check: dict[str, Any]) -> None:
    # Very high PubMed IDs, because a lower one could be a real paper's.
    _papers(check, ("doi", "10.5555/example.two"), ("pmid", "99999999"))


@pytest.mark.parametrize(
    ("index", "change", "message"),
    [
        (0, lambda c: c.update(extra=1), "schema at the object"),
        (0, lambda c: c.pop("moderation_status"), "schema at the object"),
        (0, lambda c: c.update(correction_notice=None), "schema at correction_notice"),
        (0, lambda c: c.update(public_sequence=True), "schema at public_sequence"),
        (0, lambda c: c.update(public_sequence=2.5), "not the format's JSON"),
        (0, lambda c: c.update(publication_id="x"), "schema at publication_id"),
        (0, lambda c: c.update(publication_revision_id=number(9)), "was current"),
        (0, lambda c: c.update(policy_version="other/1"), "another policy"),
        (0, lambda c: said(c).update(whole_paper_result="passed"), "schema at fields"),
        (0, lambda c: said(c).update(source_name="Someone else"), "not the source's"),
        (0, lambda c: credit(c).update(credit_text="<b>x</b>"), "plain text"),
        (0, lambda c: said(c).update(source_id="scan\n"), "schema at fields"),
        (0, lambda c: said(c)["fields"][1].update(value="yes"), "not a flag"),
        (0, lambda c: said(c)["fields"].append(said(c)["fields"][0]), "same name"),
        (0, lambda c: c["fields"].update(work_identifiers=[]), "schema at fields"),
        (0, lambda c: _papers(c, ("doi", "10.5555/a"), ("doi", "10.5555/b")), "same kind"),
        (0, lambda c: _papers(c, ("pmid", "99999998"), ("pmid", "99999999")), "same kind"),
        (1, lambda c: credit(c).update(license_uri=credit(c)["license_uri"] + " "), "license_uri"),
        (
            0,
            lambda c: (
                _two_identifiers(c),
                c["fields"]["work_identifiers"].reverse(),
                said(c).update(checked_work_identifiers=c["fields"]["work_identifiers"]),
            ),
            "out of order",
        ),
        (
            1,
            lambda c: (
                c["fields"]["work_identifiers"][0].update(value="10.5555/Example.One"),
                said(c).update(checked_work_identifiers=c["fields"]["work_identifiers"]),
            ),
            "canonical form",
        ),
        (1, lambda c: said(c)["fields"][3].update(value="2026-02-30"), "not a date"),
        (1, lambda c: said(c)["fields"][3].update(value="2026-99-99"), "not a date"),
        (1, lambda c: said(c)["fields"][3].update(value="20261201"), "not a date"),
        (1, lambda c: said(c).update(producer_text_included=False), "producer_text_included"),
        (1, lambda c: said(c)["fields"][0]["value"][0].pop("result"), "without its columns"),
        (1, lambda c: said(c)["fields"][0].pop("columns"), "without columns"),
        (
            1,
            lambda c: c["correction_notice"].update(corrected_at="2026-12-02T03:04:05+01:00"),
            "UTC",
        ),
    ],
)
def test_a_changed_check_is_refused(
    tmp_path: Path, index: int, change: Callable[[dict[str, Any]], object], message: str
) -> None:
    folder = write_release(tmp_path / "release", edited(index, change))
    with pytest.raises(ReleaseError, match=message):
        check_release(folder)


@pytest.mark.parametrize(
    "events",
    [
        pytest.param(EVENTS[:-1], id="short"),
        pytest.param([*EVENTS[:3], *EVENTS[4:]], id="gap"),
        pytest.param([{**EVENTS[0], "event_kind": "revision"}, *EVENTS[1:]], id="kind"),
        pytest.param([*EVENTS[:4], {**EVENTS[4], "prior_revision_id": number(9)}], id="prior"),
        pytest.param([{**EVENTS[0], "publication_event_id": "x"}, *EVENTS[1:]], id="uuid"),
        pytest.param(
            [EVENTS[0], EVENTS[1], {**EVENTS[2], "publication_event_id": number(301)}, *EVENTS[3:]],
            id="event-id-twice",
        ),
        pytest.param(
            [
                *EVENTS[:2],
                *({**event, "publication_revision_id": number(201)} for event in EVENTS[2:4]),
                EVENTS[4],
            ],
            id="revision-id-twice",
        ),
    ],
)
def test_a_changed_history_is_refused(tmp_path: Path, events: list[dict[str, Any]]) -> None:
    folder = write_release(tmp_path / "release", CHECKS, events)
    with pytest.raises(ReleaseError):
        check_release(folder)


@pytest.mark.parametrize("checks", [CHECKS[:1], CHECKS[::-1], [CHECKS[0], *CHECKS], []])
def test_a_missing_or_repeated_check_is_refused(
    tmp_path: Path, checks: list[dict[str, Any]]
) -> None:
    with pytest.raises(ReleaseError):
        check_release(write_release(tmp_path / "release", checks))


@pytest.mark.parametrize(
    "line",
    [
        pytest.param(b"[" * 100_000 + b"]" * 100_000, id="deep-list"),
        pytest.param(b'{"a":' * 900 + b"1" + b"}" * 900, id="deep-object"),
        pytest.param(
            json.dumps(CHECKS[0]).replace("an example", "\\ud800").encode(), id="surrogate"
        ),
        pytest.param(b'{"a":1,"a":2}', id="repeated-key"),
        pytest.param(b"9" * 5000, id="long-number"),
        pytest.param(b"NaN", id="not-a-number"),
        pytest.param(b"null", id="null"),
        pytest.param(b"", id="empty"),
    ],
)
def test_a_hostile_line_is_refused_without_a_crash(tmp_path: Path, line: bytes) -> None:
    for name in NAMES:
        folder = write_release(tmp_path / name)
        lines = gzip.decompress((folder / name).read_bytes()).splitlines()
        content = gzip.compress(b"\n".join([line, *lines[1:]]) + b"\n", mtime=0)
        (folder / name).write_bytes(content)
        manifest = json.loads((folder / "manifest.json").read_text())
        entry = next(item for item in manifest["files"] if item["name"] == name)
        entry.update(sha256=hashlib.sha256(content).hexdigest(), bytes=len(content))
        text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        (folder / "manifest.json").write_bytes(text.encode())
        with pytest.raises(ReleaseError, match=f"{name} line 1"):
            check_release(folder)


def _repack(folder: Path) -> None:
    text = gzip.decompress((folder / CHECKS_FILE).read_bytes())
    (folder / CHECKS_FILE).write_bytes(gzip.compress(text, compresslevel=1, mtime=1))


def _sources(folder: Path) -> None:
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["sources"][0]["records"] = 7
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    (folder / "manifest.json").write_bytes(text.encode())


def _swap_for_folder(path: Path) -> None:
    path.unlink()
    path.mkdir()


def _link(folder: Path) -> None:
    moved = folder.parent / "elsewhere"
    (folder / CHECKS_FILE).rename(moved)
    (folder / CHECKS_FILE).symlink_to(moved)


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(lambda f: (f / LIFECYCLE_FILE).unlink(), id="missing-file"),
        pytest.param(lambda f: (f / "extra.txt").write_bytes(b"x"), id="extra-file"),
        pytest.param(lambda f: (f / CHECKS_FILE).write_bytes(b""), id="empty-file"),
        pytest.param(lambda f: (f / "manifest.json").write_bytes(b"{}"), id="empty-manifest"),
        pytest.param(lambda f: (f / "manifest.json").write_bytes(b"\xff"), id="not-text"),
        pytest.param(_repack, id="other-bytes"),
        pytest.param(_sources, id="source-count"),
        pytest.param(_link, id="link"),
        pytest.param(lambda f: _swap_for_folder(f / CHECKS_FILE), id="folder-as-data"),
        pytest.param(lambda f: _swap_for_folder(f / "manifest.json"), id="folder-as-manifest"),
    ],
)
def test_a_damaged_folder_is_refused(folder: Path, damage: Callable[[Path], object]) -> None:
    damage(folder)
    with pytest.raises(ReleaseError):
        check_release(folder)


@pytest.mark.parametrize("name", ["manifest.json", *NAMES])
@pytest.mark.parametrize("call", ["read", "fstat"])
def test_a_failing_disk_is_a_release_error(
    folder: Path, monkeypatch: pytest.MonkeyPatch, name: str, call: str
) -> None:
    release = check_release(folder)
    target = (folder / name).stat().st_ino
    real_open, real_stat = os.fdopen, os.fstat

    class Failing(io.BufferedReader):
        def read(self, size: int | None = -1, /) -> bytes:
            raise OSError(5, "Input/output error")

    def opening(descriptor: int, mode: str) -> Any:
        if real_stat(descriptor).st_ino != target:
            return real_open(descriptor, mode)
        return Failing(io.FileIO(descriptor, "rb"))

    def asking(descriptor: int) -> os.stat_result:
        found = real_stat(descriptor)
        if found.st_ino == target:
            raise OSError(5, "Input/output error")
        return found

    if call == "read":
        monkeypatch.setattr(os, "fdopen", opening)
    else:
        monkeypatch.setattr(os, "fstat", asking)
    with pytest.raises(ReleaseError, match=f"{name} can't be read"):
        check_release(folder)
    if name == CHECKS_FILE:
        with pytest.raises(ReleaseError, match="can't be read"):
            list(release.checks())
    assert main(["check", str(folder)]) == 1


def test_a_correction_needs_a_new_revision(tmp_path: Path) -> None:
    def itself(check: dict[str, Any]) -> None:
        check["publication_revision_id"] = number(201)
        del check["correction_notice"]

    events = [*EVENTS[:4], {**EVENTS[4], "publication_revision_id": number(201)}]
    with pytest.raises(ReleaseError, match="line 5 does not follow"):
        check_release(write_release(tmp_path / "release", edited(1, itself), events))


def _only_withdrawn(folder: Path) -> Path:
    events = [
        {**EVENTS[2], "public_sequence": 1, "publication_event_id": number(301)},
        {**EVENTS[3], "public_sequence": 2, "publication_event_id": number(302)},
    ]
    return write_release(folder, [], events)


def test_an_empty_release_still_needs_a_gzip_file(tmp_path: Path) -> None:
    folder = _only_withdrawn(tmp_path / "release")
    assert list(check_release(folder).checks()) == []
    (folder / CHECKS_FILE).write_bytes(b"")
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["files"][0].update(sha256=hashlib.sha256(b"").hexdigest(), bytes=0)
    (folder / "manifest.json").write_bytes(
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    )
    with pytest.raises(ReleaseError, match="not a whole gzip file"):
        check_release(folder)


def _members(folder: Path) -> tuple[bytes, bytes]:
    lines = gzip.decompress((folder / CHECKS_FILE).read_bytes()).splitlines(keepends=True)
    return gzip.compress(lines[0], mtime=0), gzip.compress(lines[1], mtime=0)


def _flagged(content: bytes, flags: int, extra: bytes = b"") -> bytes:
    return content[:3] + bytes([flags]) + content[4:10] + extra + content[10:]


@pytest.mark.parametrize(
    "repack",
    [
        pytest.param(lambda f: b"".join(_members(f)), id="two-streams"),
        pytest.param(lambda f: (f / CHECKS_FILE).read_bytes() + b"\0" * 8, id="padding"),
        pytest.param(lambda f: (f / CHECKS_FILE).read_bytes()[:-1], id="cut-off"),
        pytest.param(lambda f: _flagged((f / CHECKS_FILE).read_bytes(), 0xE0), id="flags"),
        pytest.param(lambda f: _flagged((f / CHECKS_FILE).read_bytes(), 2, b"xx"), id="header-crc"),
    ],
)
def test_only_one_sound_gzip_stream_is_accepted(
    folder: Path, repack: Callable[[Path], bytes]
) -> None:
    content = repack(folder)
    (folder / CHECKS_FILE).write_bytes(content)
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["files"][0].update(sha256=hashlib.sha256(content).hexdigest(), bytes=len(content))
    (folder / "manifest.json").write_bytes(
        (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    )
    with pytest.raises(ReleaseError, match="gzip"):
        check_release(folder)


def test_half_a_surrogate_pair_in_the_manifest_is_refused(folder: Path) -> None:
    manifest = json.loads((folder / "manifest.json").read_text())
    manifest["notices"] = ["\ud800"]
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    (folder / "manifest.json").write_bytes(text.encode())
    with pytest.raises(ReleaseError, match="not Unicode"):
        check_release(folder)


def test_a_reader_can_set_lower_limits(folder: Path) -> None:
    for limits in (Limits(max_lines=4), Limits(max_file_bytes=99), Limits(max_unpacked_bytes=99)):
        with pytest.raises(ReleaseError, match="this reader accepts"):
            check_release(folder, limits)


def test_the_command(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    digest = check_release(folder).sha256
    assert main(["check", str(folder), "--sha256", digest]) == 0
    printed = capsys.readouterr().out
    assert digest in printed and "scan: 1 (no licence declared)" in printed
    assert main(["check", str(folder), "--sha256", "0" * 64]) == 1
    assert "not the published one" in capsys.readouterr().err
    assert main(["check", str(folder / "nowhere")]) == 1


def test_the_command_spells_out_control_characters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    licence = "https://example.org/\x1b[2J\u202e"
    checks = edited(0, lambda c: credit(c).update(license_uri=licence))
    folder = write_release(tmp_path / "release", checks)
    assert main(["check", str(folder)]) == 0
    main(["check", str(tmp_path / "\x1b[2J")])
    printed = "".join(capsys.readouterr())
    assert "\x1b" not in printed and "\u202e" not in printed
    assert "\\x1b[2J" in printed


def test_the_command_works_in_an_old_encoding(tmp_path: Path) -> None:
    checks = edited(0, lambda c: credit(c).update(license_uri="https://example.org/许可/é"))
    folder = write_release(tmp_path / "release", checks)
    ran = subprocess.run(
        [sys.executable, "-m", "paper_checks_tools.cli", "check", str(folder)],
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        capture_output=True,
    )
    assert ran.returncode == 0, ran.stderr
    assert "https://example.org/\\u8bb8\\u53ef/é" in ran.stdout.decode("cp1252")

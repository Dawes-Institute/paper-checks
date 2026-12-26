"""The notes that go with a dataset release."""

from __future__ import annotations

import copy
import os
import subprocess
import sys
from pathlib import Path

import pytest
from release_notes import licence, main, notes
from synthetic import CHECKS, EVENTS, number, write_release

from paper_checks_tools import check_release


def test_the_notes_give_the_digest_and_each_sources_terms(tmp_path: Path) -> None:
    release = check_release(write_release(tmp_path / "release"))
    text = notes(release)
    assert text.startswith("2 public checks from 2 sources, as they stood after event 5")
    assert release.sha256 in text
    assert "| Fictional Scan | scan | 1 | None declared |" in text
    assert "](https://creativecommons.org/licenses/by/4.0/) |" in text


def test_each_name_keeps_its_own_licence(tmp_path: Path) -> None:
    ben = copy.deepcopy(CHECKS[0])
    ben.update(public_sequence=3, publication_id=number(103))
    ben.update(publication_revision_id=number(203), publication_event_id=number(303))
    for place in (ben["fields"]["source_attribution"][0], ben["fields"]["source_assertion"]):
        place["source_name"] = "Ben"
    ben["fields"]["source_attribution"][0]["license_uri"] = "https://example.org/terms"
    first = copy.deepcopy(CHECKS[1])
    first.update(public_sequence=1, publication_revision_id=number(201))
    first.update(publication_event_id=number(301))
    del first["correction_notice"]
    release = check_release(
        write_release(tmp_path / "release", [first, CHECKS[0], ben], EVENTS[:3])
    )
    link = licence("https://example.org/terms")
    terms = f"Ben: {link}; Fictional Scan: None declared"
    assert f"| Ben, Fictional Scan | scan | 2 | {terms} |" in notes(release)


def test_a_sources_name_cant_add_markup(tmp_path: Path) -> None:
    checks = copy.deepcopy(CHECKS)
    fields = checks[0]["fields"]
    for place in (fields["source_attribution"][0], fields["source_assertion"]):
        place["source_name"] = "A|B @someone #1 www.example.org [link](https://example.org)"
    text = notes(check_release(write_release(tmp_path / "release", checks)))
    b = "<!-- -->"
    name = rf"A\|B @{b}someone \#{b}1 www{b}.example.org \[link\](https:{b}//example.org)"
    assert f"| {name} | scan | 1 |" in text


def test_sources_that_share_a_name_have_their_own_rows(tmp_path: Path) -> None:
    checks = copy.deepcopy(CHECKS)
    for check in checks:
        fields = check["fields"]
        for place in (fields["source_attribution"][0], fields["source_assertion"]):
            place["source_name"] = "Same Name"
    text = notes(check_release(write_release(tmp_path / "release", checks)))
    assert "| Same Name | recompute | 1 |" in text and "| Same Name | scan | 1 |" in text


def test_a_licences_address_survives() -> None:
    uri = "https://example.org/@project/a_(b)|c*d?x=1&y=2#é"
    link = licence(uri)
    assert link.endswith("](https://example.org/@project/a_%28b%29%7Cc%2Ad?x=1&amp;y=2#%C3%A9)")
    assert "|" not in link.replace("\\|", "") and "@project" not in link.split("](")[0]
    assert licence("https://example.org/?x=1&copy;=2").endswith("?x=1&amp;copy;=2)")
    assert licence("https://[2001:db8::1]/terms").endswith("](https://[2001:db8::1]/terms)")


def test_an_error_spells_out_control_characters(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        main([str(tmp_path / "\x1b[2J")])
    assert "\x1b" not in str(stopped.value) and "\\x1b[2J" in str(stopped.value)


def test_the_notes_are_utf_8_everywhere(tmp_path: Path) -> None:
    checks = copy.deepcopy(CHECKS)
    fields = checks[0]["fields"]
    for place in (fields["source_attribution"][0], fields["source_assertion"]):
        place["source_name"] = "Müller’s checks"
    folder = write_release(tmp_path / "release", checks)
    script = Path(__file__).parents[1] / "scripts" / "release_notes.py"
    written = subprocess.run(
        [sys.executable, str(script), str(folder)],
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        check=True,
        capture_output=True,
    ).stdout
    assert "| Müller’s checks | scan | 1 |" in written.decode("utf-8")
    assert b"\r" not in written

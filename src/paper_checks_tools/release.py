"""Check and read a release of the Paper Checks dataset.

A release is a folder of three files: `manifest.json`, `checks.ndjson.gz` (one
published check per line) and `lifecycle.ndjson.gz` (every event that led to them,
by identifiers only). docs/format.md describes them.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cache
from importlib.resources import files
from itertools import islice
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple
from uuid import UUID

from jsonschema_rs import Draft202012Validator, ValidationError

from paper_checks_tools._rules import Json, RuleError, check_rules, uuids

MANIFEST_FILE = "manifest.json"
CHECKS_FILE = "checks.ndjson.gz"
LIFECYCLE_FILE = "lifecycle.ndjson.gz"
CHECK_SCHEMA = "approved-public-identifiers/3"
LIFECYCLE_SCHEMA = "paper-checks-bulk-lifecycle/1"
MAX_MANIFEST_BYTES = 16 << 20
MAX_LINE_BYTES = (512 << 10) + 1
_CHUNK = 1 << 20
_CREDIT = ("source_name", "source_uri", "license_uri", "credit_text")
_Credit = tuple[str, str | None, str | None, str]
_OTHER_SOURCES = "The manifest's sources are not the checks' sources"


class ReleaseError(Exception):
    """The folder is not a whole, unchanged release; the message says why."""


@dataclass(frozen=True)
class Limits:
    """The most this reader accepts of each data file, whatever the manifest says.

    `max_lines` is what bounds memory: see docs/format.md.
    """

    max_file_bytes: int = 2 << 30
    max_unpacked_bytes: int = 16 << 30
    max_lines: int = 2_000_000


@dataclass(frozen=True)
class Release:
    """A release that `check_release` has passed.

    Reading it again checks the files against the manifest it passed with, under the same
    limits, so a file that was swapped after the check is refused before its first line.
    One that is written to during the read raises ReleaseError at the end of the read.
    """

    folder: Path
    sha256: str
    limits: Limits
    _raw: bytes = field(repr=False)

    @property
    def manifest(self) -> Json:
        """A fresh copy of the manifest each time, so changing one changes no later read."""
        return dict(json.loads(self._raw))

    def checks(self) -> Iterator[Json]:
        """Every check, in the order of its latest event."""
        for line in self._read(CHECKS_FILE):
            try:
                check = json.loads(line)
            except (ValueError, RecursionError):
                raise ReleaseError(f"{CHECKS_FILE} changed while it was read") from None
            yield check

    def changes_since(self, older: Release) -> Iterator[Json]:
        """Every event after an older release, once its whole history is found in this one.

        Use it to find which checks in an older download were later corrected or withdrawn.
        """
        old, new = older.manifest, self.manifest
        if old["generation"] != new["generation"]:
            raise ReleaseError(
                "The older release has another generation, so start again from this one"
            )
        if old["upto"] > new["upto"]:
            raise ReleaseError("The older release is newer than this one")
        lines = self._read(LIFECYCLE_FILE)
        for line in older._read(LIFECYCLE_FILE):
            if next(lines, None) != line:
                raise ReleaseError("The older release is not an earlier state of this one")
        for sequence, line in enumerate(lines, old["upto"] + 1):
            yield _line(line, "lifecycle", f"{LIFECYCLE_FILE} line {sequence}")

    def _read(self, name: str) -> Iterator[bytes]:
        entry = next(item for item in self.manifest["files"] if item["name"] == name)
        with _data(self.folder, entry, self.limits) as lines:
            yield from lines


class _Current(NamedTuple):
    revision: str
    event: str
    sequence: int


@dataclass
class _Tally:
    source_id: str
    records: int = 0
    credits: set[_Credit] = field(default_factory=set)


def check_release(
    folder: str | Path, limits: Limits | None = None, *, sha256: str | None = None
) -> Release:
    """Check every line of a downloaded release, or raise ReleaseError.

    Passing means that the folder is one whole release that agrees with its own
    manifest. To know that it is the release that was published, pass the published
    SHA-256 of its manifest, which covers both data files through their digests.
    """
    # Absolute, so that a Release still finds its files if the program changes directory.
    folder, limits = Path(folder).absolute(), limits or Limits()
    manifest, raw = _manifest(folder)
    digest = hashlib.sha256(raw).hexdigest()
    if sha256 is not None and sha256.strip().lower() != digest:
        raise ReleaseError(f"{MANIFEST_FILE} is not the published one")
    entries = {item["name"]: item for item in manifest["files"]}
    with _data(folder, entries[LIFECYCLE_FILE], limits) as lines:
        current = _replay(lines, manifest)
    with _data(folder, entries[CHECKS_FILE], limits) as lines:
        tallies = _match(lines, manifest, current)
    if _sources(tallies) != manifest["sources"]:
        raise ReleaseError(_OTHER_SOURCES)
    return Release(folder, digest, limits, raw)


def _manifest(folder: Path) -> tuple[Json, bytes]:
    """The manifest and the very bytes that it was read from."""
    try:
        if folder.is_symlink() or not folder.is_dir():
            raise ReleaseError(f"{folder} is not a folder")
        with os.scandir(folder) as entries:  # Never the whole of a folder with a million files.
            found = {entry.name for entry in islice(entries, 4)}
    except OSError:
        raise ReleaseError(f"{folder} can't be read") from None
    if found != {MANIFEST_FILE, CHECKS_FILE, LIFECYCLE_FILE}:
        raise ReleaseError("A release holds exactly its manifest and two data files")
    with _regular(folder / MANIFEST_FILE) as handle:
        raw = handle.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ReleaseError("The manifest is too large")
    manifest = _parse(raw, "manifest", MANIFEST_FILE)
    try:
        json.dumps(manifest, ensure_ascii=False).encode()
    except UnicodeEncodeError:  # Half of a surrogate pair, which JSON's escapes allow.
        raise ReleaseError("The manifest has text that is not Unicode") from None
    if raw != (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode():
        raise ReleaseError("The manifest is not in its canonical form")
    try:
        uuids([manifest["generation"]])
    except RuleError as error:
        raise ReleaseError(f"{MANIFEST_FILE}: {error}") from None
    schemas = {item["name"]: item["line_schema"] for item in manifest["files"]}
    if len(manifest["files"]) != 2 or set(schemas) != {CHECKS_FILE, LIFECYCLE_FILE}:
        raise ReleaseError("The manifest does not list exactly the two data files")
    if schemas != {CHECKS_FILE: CHECK_SCHEMA, LIFECYCLE_FILE: LIFECYCLE_SCHEMA}:
        raise ReleaseError("The data files are in a version that this reader does not know")
    if manifest["release_id"] != f"{manifest['generation']}-{manifest['upto']}":
        raise ReleaseError("The release id does not name its generation and sequence")
    return manifest, raw


# ---------------------------------------------------------------- the two data files


def _replay(lines: Iterator[bytes], manifest: Json) -> dict[str, _Current]:
    """Follow the events from the first; return what was current at the end."""
    current: dict[str, _Current] = {}
    last: dict[str, str] = {}
    events: set[str] = set()
    revisions: set[str] = set()
    sequence, head = 0, None
    for sequence, line in enumerate(lines, 1):
        where = f"{LIFECYCLE_FILE} line {sequence}"
        event = _line(line, "lifecycle", where)
        paper, revision = event["publication_id"], event["publication_revision_id"]
        kind, head = event["event_kind"], event["publication_event_id"]
        try:
            uuids([paper, revision, head])
        except RuleError as error:
            raise ReleaseError(f"{where}: {error}") from None
        held = current.get(paper)
        follows = (
            event["public_sequence"] == sequence
            and head not in events
            and (kind == "withdrawn" or revision not in revisions)
            and (kind == "initial") == (paper not in last)
            and (kind != "withdrawn" or (held is not None and held.revision == revision))
            and event["prior_revision_id"] == (last[paper] if kind == "revision" else None)
        )
        if not follows:
            raise ReleaseError(f"{where} does not follow from the events before it")
        last[paper] = revision
        events.add(head)
        revisions.add(revision)
        if kind == "withdrawn":
            del current[paper]
        else:
            current[paper] = _Current(revision, head, sequence)
    if sequence != manifest["upto"] or head != manifest["head_event_id"]:
        raise ReleaseError("The lifecycle does not end where the manifest says")
    if len(current) != manifest["approved_count"]:
        raise ReleaseError("The lifecycle does not leave as many checks as the manifest says")
    return current


def _match(
    lines: Iterator[bytes], manifest: Json, current: dict[str, _Current]
) -> dict[str, _Tally]:
    """Every current check exactly once, in the order of its event."""
    tallies: dict[str, _Tally] = {}
    # Only credits that the manifest lists are kept, so its size bounds them too.
    listed = {
        (source["source_key"], tuple(credit[name] for name in _CREDIT))
        for source in manifest["sources"]
        for credit in source["credits"]
    }
    count = previous = 0
    for count, line in enumerate(lines, 1):
        where = f"{CHECKS_FILE} line {count}"
        check = _line(line, "check", where)
        try:
            check_rules(check)
        except RuleError as error:
            raise ReleaseError(f"{where}: {error}") from None
        found = _Current(
            check["publication_revision_id"],
            check["publication_event_id"],
            check["public_sequence"],
        )
        if current.get(check["publication_id"]) != found:
            raise ReleaseError(f"{where} is not a check that was current")
        # Each sequence belongs to one check, so rising sequences also mean no repeats.
        if found.sequence <= previous:
            raise ReleaseError(f"{where} is repeated or out of order")
        if any(check[key] != manifest[key] for key in ("policy_version", "policy_fingerprint")):
            raise ReleaseError(f"{where} was published under another policy")
        previous = found.sequence
        source, credit = _credited(check)
        if (source, credit) not in listed:
            raise ReleaseError(_OTHER_SOURCES)
        _tally(tallies, source, credit)
    if count != len(current):
        raise ReleaseError(f"{CHECKS_FILE} does not hold every current check")
    return tallies


def _credited(check: Json) -> tuple[str, _Credit]:
    """The source that a check counts towards, and its credit as the manifest writes it.

    The registry trims the name and the text in a manifest, but leaves the check as published.
    """
    fields = check["fields"]
    credit = fields["source_attribution"][0]
    # The first SaneCite records carry no source_id.
    return fields["source_assertion"].get("source_id", "sanecite"), (
        credit["source_name"].strip(),
        credit["source_uri"],
        credit["license_uri"],
        credit["credit_text"].strip(),
    )


def _tally(tallies: dict[str, _Tally], source: str, credit: _Credit) -> None:
    tally = tallies.setdefault(source, _Tally(source))
    tally.records += 1
    tally.credits.add(credit)


def _sources(tallies: dict[str, _Tally]) -> list[Json]:
    return [
        {
            "source_key": key,
            "source_id": tally.source_id,
            "records": tally.records,
            "credits": [
                dict(zip(_CREDIT, credit, strict=True))
                for credit in sorted(tally.credits, key=lambda parts: [p or "" for p in parts])
            ],
        }
        for key, tally in sorted(tallies.items())
    ]


# ---------------------------------------------------------------- files and lines


@contextmanager
def _regular(path: Path) -> Iterator[BinaryIO]:
    """An ordinary file, never a link or a device, that nobody writes to while it is read."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_BINARY", 0)
    try:
        if path.is_symlink():
            raise OSError
        descriptor = os.open(path, flags)
    except OSError:
        raise ReleaseError(f"{path.name} can't be opened as a regular file") from None
    try:
        try:
            before = os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode):
                raise ReleaseError(f"{path.name} is not a regular file")
        except BaseException:
            os.close(descriptor)
            raise
        with os.fdopen(descriptor, "rb") as handle:
            yield handle
            after = os.fstat(handle.fileno())
    except OSError:
        raise ReleaseError(f"{path.name} can't be read") from None
    if _version(before) != _version(after):
        raise ReleaseError(f"{path.name} changed while it was read")


def _version(status: os.stat_result) -> tuple[int, int, int]:
    return status.st_size, status.st_mtime_ns, status.st_ctime_ns


@contextmanager
def _data(folder: Path, entry: Json, limits: Limits) -> Iterator[Iterator[bytes]]:
    """A data file's lines, once its size and digest match the manifest."""
    name = entry["name"]
    with _regular(folder / name) as handle:
        size = os.fstat(handle.fileno()).st_size
        if max(size, entry["bytes"]) > limits.max_file_bytes or entry["lines"] > limits.max_lines:
            raise ReleaseError(f"{name} is larger than this reader accepts")
        if size != entry["bytes"] or _sha256(handle, size) != entry["sha256"]:
            raise ReleaseError(f"{name} does not match the manifest")
        handle.seek(0)
        yield _lines(_Unpacked(handle, name, size), entry, limits.max_unpacked_bytes)


class _Unpacked(io.RawIOBase):
    """The text of a gzip file of `size` bytes, with the digest of the bytes behind it.

    zlib checks the whole gzip header, which Python's gzip module doesn't.
    """

    def __init__(self, handle: BinaryIO, file: str, size: int) -> None:
        self._handle, self._file, self._left = handle, file, size
        self._gzip = zlib.decompressobj(wbits=31)
        self.digest = hashlib.sha256()

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any, /) -> int:
        while not self._gzip.eof:
            packed = self._gzip.unconsumed_tail or self._take()
            try:
                text = self._gzip.decompress(packed, len(buffer))
            except zlib.error:
                raise ReleaseError(f"{self._file} is not a whole gzip file") from None
            if text:
                buffer[: len(text)] = text
                return len(text)
            if not packed and not self._gzip.eof:
                raise ReleaseError(f"{self._file} is not a whole gzip file")
        if self._gzip.unused_data or self._take():
            raise ReleaseError(f"{self._file} has something after its gzip stream")
        return 0

    def _take(self) -> bytes:
        chunk = self._handle.read(min(_CHUNK, self._left + 1))
        self._left -= len(chunk)
        if self._left < 0:
            raise ReleaseError(f"{self._file} changed while it was read")
        self.digest.update(chunk)
        return chunk


def _lines(unpacked_file: _Unpacked, entry: Json, max_unpacked_bytes: int) -> Iterator[bytes]:
    count = unpacked = 0
    name = entry["name"]
    text = io.BufferedReader(unpacked_file, _CHUNK)
    while line := text.readline(MAX_LINE_BYTES + 1):
        if len(line) > MAX_LINE_BYTES or not line.endswith(b"\n"):
            raise ReleaseError(f"{name} has a line that is too long or unended")
        unpacked += len(line)
        if unpacked > max_unpacked_bytes:
            raise ReleaseError(f"{name} unpacks to more than this reader accepts")
        count += 1
        if count > entry["lines"]:
            raise ReleaseError(f"{name} has more lines than the manifest says")
        yield line[:-1]
    if count != entry["lines"]:
        raise ReleaseError(f"{name} has fewer lines than the manifest says")
    # File times can miss a rewrite, so the bytes behind these lines are hashed as well.
    if unpacked_file.digest.hexdigest() != entry["sha256"]:
        raise ReleaseError(f"{name} changed while it was read")


def _sha256(handle: BinaryIO, size: int) -> str:
    """The digest of a file of `size` bytes, reading at most one byte more."""
    digest = hashlib.sha256()
    left = size + 1
    while left and (chunk := handle.read(min(_CHUNK, left))):
        left -= len(chunk)
        digest.update(chunk)
    return digest.hexdigest()


def _line(raw: bytes, schema: str, where: str) -> Json:
    value = _parse(raw, schema, where)
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    # Half of a surrogate pair is legal in JSON's escapes but not in UTF-8.
    if text.encode(errors="replace") != raw:
        raise ReleaseError(f"{where} is not in its canonical form")
    return value


def _no_floats(value: str) -> Any:
    raise ValueError(f"{value} is not a whole number")


def _parse(raw: bytes, schema: str, where: str) -> Json:
    try:
        value = json.loads(raw.decode(), parse_float=_no_floats, parse_constant=_no_floats)
    except (ValueError, RecursionError):
        raise ReleaseError(f"{where} is not the format's JSON") from None
    try:
        _validator(schema).validate(value)
    except ValidationError as error:
        path = "/".join(str(part) for part in error.instance_path) or "the object"
        raise ReleaseError(f"{where} does not match its schema at {path}") from None
    except ValueError:
        raise ReleaseError(f"{where} is nested too deeply") from None
    return dict(value)


def _uuid(value: str) -> bool:
    """A UUID in its usual spelling."""
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


@cache
def _validator(name: str) -> Draft202012Validator:
    text = (files("paper_checks_tools") / "schemas" / f"{name}.schema.json").read_text("utf-8")
    return Draft202012Validator(json.loads(text), formats={"uuid": _uuid}, validate_formats=True)

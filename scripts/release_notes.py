"""Write the notes of a dataset release from its folder: python scripts/release_notes.py FOLDER.

It checks the whole release first. docs/releasing.md says where this fits.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from urllib.parse import quote

from paper_checks_tools import Release, ReleaseError, check_release
from paper_checks_tools.cli import plain

# GitHub takes only files under 2 GiB.
MAX_ASSET_BYTES = (2 << 30) - 1


def notes(release: Release) -> str:
    manifest = release.manifest
    sources = manifest["sources"]
    lines = [
        f"{manifest['approved_count']:,} public checks from {len(sources)} sources, as they stood"
        f" after event {manifest['upto']:,} of the registry.",
        "",
        "A check is its source's assertion about one paper. It isn't a verdict on the paper, and"
        " nobody here has confirmed it.",
        "",
        "SHA-256 of `manifest.json`, which covers the other two files:",
        "",
        "```",
        release.sha256,
        "```",
        "",
        "Put the three files in a folder of their own, then run"
        " `paper-checks check FOLDER --sha256` with that value.",
        "",
        "## Sources and their terms",
        "",
        "Each source sets its own terms, and quoted passages keep the terms of the paper that they"
        " come from. Where no licence is declared, ask the source before you reuse its checks.",
        "",
        "| Source | Id | Checks | Licence |",
        "| --- | --- | ---: | --- |",
    ]
    for source in sources:
        credits = sorted({(c["source_name"], c["license_uri"] or "") for c in source["credits"]})
        names = [escaped(name) for name in dict.fromkeys(name for name, _ in credits)]
        terms = [licence(uri) for uri in dict.fromkeys(uri for _, uri in credits)]
        if len(names) > 1 and len(terms) > 1:
            terms = [f"{escaped(name)}: {licence(uri)}" for name, uri in credits]
        # Two sources can share a name, so each row also gives the id that the manifest uses.
        row = [", ".join(names), escaped(source["source_id"]), f"{source['records']:,}"]
        lines.append(f"| {' | '.join([*row, '; '.join(terms)])} |")
    left_out = [f"- {escaped(item)}" for item in manifest["not_included"]]
    return "\n".join([*lines, "", "## Not included", "", *left_out, ""])


def licence(uri: str) -> str:
    """A link to a licence, whatever characters its address has."""
    if not uri:
        return "None declared"
    # Everything that means something in Markdown or a table is percent-encoded.
    address = quote(uri, safe="/:?#[]@!$&'+,;=%~").replace("&", "&amp;")
    return f"[{escaped(uri)}]({address})"


def escaped(text: str) -> str:
    """Text from a release as plain words in Markdown."""
    text = "".join(c if c.isprintable() else " " for c in text)
    text = re.sub(r"([\\`*_\[\]<>|~#&])", r"\\\1", text)
    # GitHub turns these into mentions, issue numbers and links by itself, even when escaped.
    return re.sub(r"@|#|:(?=//)|www(?=\.)", r"\g<0><!-- -->", text, flags=re.IGNORECASE)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder")
    try:
        release = check_release(parser.parse_args(argv).folder)
    except ReleaseError as error:
        raise SystemExit(f"Not a valid release: {plain(str(error))}") from None
    for item in release.manifest["files"]:
        if item["bytes"] > MAX_ASSET_BYTES:
            raise SystemExit(f"{item['name']} is too large for a GitHub release")
    # In UTF-8 whatever the system's own encoding is, because this becomes a file for GitHub.
    sys.stdout.buffer.write(notes(release).encode())


if __name__ == "__main__":
    main()

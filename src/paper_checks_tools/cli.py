"""`paper-checks`: check a downloaded release from the command line."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from paper_checks_tools.release import ReleaseError, check_release


def plain(text: str) -> str:
    """Text from a release with anything spelled out that could steer or stop the terminal."""
    text = "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in text)
    encoding = sys.stdout.encoding or "utf-8"
    return text.encode(encoding, "backslashreplace").decode(encoding)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="paper-checks", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check every line of a release's folder")
    check.add_argument("folder")
    check.add_argument("--sha256", help="the published digest of manifest.json")
    arguments = parser.parse_args(argv)
    try:
        release = check_release(arguments.folder, sha256=arguments.sha256)
    except ReleaseError as error:
        print(f"Not a valid release: {plain(str(error))}", file=sys.stderr)
        return 1
    manifest = release.manifest
    print(f"Release {manifest['release_id']} is whole and unchanged.")
    print(f"manifest.json SHA-256: {release.sha256}")
    print(f"{manifest['approved_count']:,} checks from {len(manifest['sources'])} sources:")
    for source in manifest["sources"]:
        licences = {credit["license_uri"] or "no licence declared" for credit in source["credits"]}
        print(
            f"  {plain(source['source_key'])}: {source['records']:,}"
            f" ({plain('; '.join(sorted(licences)))})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

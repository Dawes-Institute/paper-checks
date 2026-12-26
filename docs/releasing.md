# Putting out a dataset release

For the people who run this repository. A dataset release is a GitHub release with the three files of
[a release](format.md) attached. Its tag is `data-` and the date the registry was read, such as
`data-2027-01-15`.

1. Check the folder, and write the notes from it:

   ```sh
   uv run paper-checks check path/to/release
   uv run python scripts/release_notes.py path/to/release > notes.md
   ```

2. Make a draft. Only people with write access can see one:

   ```sh
   gh release create data-2027-01-15 --draft \
     path/to/release/manifest.json \
     path/to/release/checks.ndjson.gz \
     path/to/release/lifecycle.ndjson.gz \
     --title "Paper Checks, 15 January 2027" --notes-file notes.md
   ```

3. Download the draft again and check it against the digest in the notes:

   ```sh
   gh release download data-2027-01-15 --dir downloaded
   uv run paper-checks check downloaded --sha256 …
   ```

4. Have someone read the notes, above all the sources and their licences. Then publish it:

   ```sh
   gh release edit data-2027-01-15 --draft=false --latest
   ```

Never replace a file in a published release. Put out a new one instead, so that a digest somebody has
written down keeps its meaning. Give releases of the code `--latest=false`, so that
`releases/latest/download/checks.ndjson.gz` always leads to the newest data.

GitHub takes files under 2 GiB each. `release_notes.py` stops if one is larger.

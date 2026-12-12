# Architecture

[Weibo Text Archiver](../README.md) keeps acquisition, storage, and presentation separate. A fetch produces one immutable `Archive`. Each Markdown output filters that snapshot independently.

## Text and offline exports

```text
Weibo HTTPS → network.py → client.py → parser.py ─┐
Schema 5 JSON → offline_archive.py ───────────────┴→ Archive
                                                     ├─ storage.py → local cache
                                                     └─ export_pipeline.py
                                                        ├─ offline_archive.py → JSON / HTML
                                                        └─ export_options.py → exporter.py
                                                           ├─ markdown_v5.py → Full
                                                           └─ ai_format.py → WEIBO_AI_2
```

- `targets.py` parses profile URLs and ranges for text and image tasks. `network.py` handles HTTPS, response limits, and retry timing. `client.py` resolves accounts, fetches pages, and retrieves long text. `performance.py` tracks request and wait times.
- `parser.py` translates upstream fields into frozen models. A missing engagement count stays unknown. Only an explicit zero counts as zero.
- `offline_archive.py` validates snapshots on request. Incremental updates overlap by one day and merge by post ID. Comments and reposted sources retain complete bodies independently. `archive_time.py` supplies the shared calendar for merging, AI output, and HTML.
- `export_pipeline.py` applies each Markdown selection independently. The offline AI preview and the saved file use the same filters, provenance, and renderer. Full Archive, JSON, and HTML use the whole snapshot. A failed HTML export still allows a JSON backup.
- `storage.py` streams JSON one post at a time and enforces the reader’s 128 MiB limit. Writers stage files in the destination directory and check cancellation before publication. Exports get a new name on collision. A regular fetch replaces the cache. A trial can only create the first snapshot.

## Integrity rules

**Pagination.** A successful empty page or a recognized end message can terminate a fetch. Login, challenge, and rate-limit signals take priority. Stopping at a date requires two consecutive older pages with fresh IDs and reliable dates. Pinned posts cannot establish this boundary.

**Text.** The client retrieves long text before rendering. A post and its reposted source have separate completeness states. Two cases can produce `INCOMPLETE` records.

1. Both long-text endpoints confirm a permission boundary. The timeline snippet stays in `text_preview`.
2. A reposted source matches a known platform notice and the expected missing author, source, and engagement fields. The notice is excluded from author text and previews.

Other unresolved acquisition failures stop the fetch. A verified empty string and a missing body have distinct meanings in both the live parser and the cache reader.

**AI files.** The renderer assigns local numbers in chronological order and only reuses bodies within a file. The planner measures rendered text after deduplication, prefers month boundaries, and budgets for the part header. A single oversized record stays intact and carries a `SIZE_TARGET` notice. See [D026](DECISIONS.md#d026--ai-analysis-layout-separates-authorship-and-is-verifiable-by-a-reader).

## Desktop and image backup

`app.py` freezes the selected options and coordinates online work through `tasking.py`. Cancellation advances the task generation so late events cannot update the active UI. `settings.py` stores preferences. `auth.py` and `credentials.py` handle QR login and local credentials. See the [security model](SECURITY.md) for network and storage boundaries.

`offline_ui.py` keeps a table of snapshot summaries and the last opened archive. Cache scans, loading, and local exports run through `DialogTask` in `ui_common.py`. Each operation has its own result queue. Tk polls it on the main thread. Closing a dialog stops delivery and cancels pending writes. Already published files remain available.

The image window has its own traversal, parser, downloader, and schema 1 manifest. It tracks declared counts, returned slots, and gaps separately. Downloads are sequential. Reruns verify existing files before reuse. The HTML exporter reads the manifest to link local images. Image results never determine text completeness.

## Development and Windows build

The runtime uses the Python standard library, Tk, and vendored `qrcode`. Use the [offline tests](../README.md#run-from-source) for verification. The optional environment check inspects imports, compilation, and assets.

```powershell
python tools/build/environment_check.py
```

To build a release, run the following command from the repository root. It installs build-only dependencies in `.venv-build`, **clears `build/`, `dist/`, and `release/`**, regenerates the icons, and packages the PyInstaller directory.

```powershell
tools\windows\BUILD_WINDOWS.bat
```

The packager verifies ZIP metadata, including nested archives, and writes `WeiboTextArchiver_Windows.zip` and `SHA256.txt` to `release/`.

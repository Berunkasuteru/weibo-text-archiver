# Changelog

## 0.10.0

- **Safer snapshots.** A 20-post trial preserves an existing cache. Cancelled and oversized writes leave the previous snapshot intact. The cache and portable JSON writers stream records and share the reader's 128 MiB limit.
- **More reliable timelines.** Login challenges and rate limits take priority over empty-page signals. Repeated pages cannot establish a date boundary. Incremental updates retain complete comments and reposted sources independently.
- **AI exports.** Previews use the same filters and renderer as saved files. Volume planning includes headers and repeated-source references in the character budget. Switching sources or size limits clears the previous file shortcut.
- **Offline work.** Cache scans and local exports run in the background. JSON and HTML report results independently. The reader rejects duplicate post IDs, inconsistent timestamps, and missing fetch details.
- **Windows interface.** A compact main form, scrollable dialogs, and per-file actions keep controls accessible on smaller displays. The UI flags AI selections that may include non-public posts and reports cache failures alongside successful files.

## 0.9.0

- **Signed-In Account Detection & Vanity URL Resolution** — Added `填入我的账号` (`identify_logged_in_account`) to query the authenticated UID and display name on demand and after QR login, plus worker-side `resolve_profile_url` support for `/n/<nickname>` and custom Weibo profile domain links. Expanded URL/UID parsing (`extract_uid` and `is_obvious_single_post_url`) for `/p/100505<uid>`, `/profile/<uid>`, `/<uid>`, `/<uid>/<tab>`, while rejecting `100808` super-topic IDs and single-post URLs cleanly.
- **Offline Schema-5 Cache Management & Incremental Merge (`离线缓存…`)** — Added read/merge workflows (`weibo_archive.offline_archive`) over local `last_success.json` snapshots without altering the write-only Schema-5 writer (`storage.py`): inspect cached accounts or browse external cache files, re-export Markdown or smaller/split AI volumes completely offline, and launch overlapping-window (`since - 1 day`) incremental updates that deduplicate and preserve complete bodies.
- **Structured JSON & Image-Linked Offline HTML Viewer** — Export normalized, credential-free portable JSON backups (`*_结构化备份.json`) and zero-external-request HTML viewers (`*_图文浏览版.html`) featuring search, type filters, chronological sorting, pagination, lightbox preview, strict HTML/script escaping, and read-only local image matching from verified `WeiboImages_<UID>/manifest.json` entries.
- **UI Preferences Persistence & Custom Settings Polish** — Persist non-sensitive UI preferences (output directory, range mode/count/since date, output selections, custom filter/options, and AI visibility toggles) atomically in `settings.json` with zero cookies/UIDs, and wrap `_open_custom_settings` in a scrollable canvas so smaller screens never clip action buttons.
- **AI Export Speed, Budget Control & Parser Accuracy** — Added an in-run render cache in `export_ai_variant`, custom character budget input (`>= 2000`) plus direct one-click open actions in the smaller AI dialog, aligned `WEIBO_AI_2` `LOCATIONS` date windows and sorting with `_calendar_time`, and expanded `_PLATFORM_TOMBSTONE_NOTICES` for nested platform-deleted posts.
- **Image Backup Resilience** — Increased timeline pagination retries (`retries=3`) with periodic pacing delays, added bounded opt-in transient retries in the UI download flow for network/timeout/429/5xx errors without retrying deterministic 403s, and enabled default output-directory fallback resolution on launch.

## 0.8.0

- Share the target UID/URL, output directory, and since-date parameters seamlessly between the main window and the Image Backup window, and normalize pasted Weibo profile URLs to UIDs when starting an image backup.
- Show an in-place retry action in the QR login dialog when a QR code expires instead of closing the dialog abruptly.
- Add per-output open actions in the post-export completion dialog and an explicit source selector in the smaller/split AI dialog when multiple outputs are generated in a single run.
- Add keyboard shortcuts (`Return` to start, `Escape` to cancel or close dialogs), click-to-activate range inputs, keyboard-accessible update notice links, and focus-follow scrolling in the main settings canvas.
- Harden Windows filename sanitization (`safe_filename`) against control characters, excessive length, and reserved Windows device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`).
- Avoid import-time filesystem creation side effects in `weibo_archive.paths`, use `tempfile.mkstemp` for normalized cache writes, cache cookie redaction reads by file `mtime`/`size`, and throttle image manifest `stat()` checks during rapid progress callbacks.
- Fix double HTML entity decoding of post text, which rewrote literal entity text and turned escaped markup into live HTML tags in exported Markdown.
- Stop the Weibo location icon from swallowing the following body text when a block-level tag separates them; inline wrappers such as the check-in link still resolve to the location.
- Flush and `fsync` exported Markdown before the atomic rename, and bound the `_2`, `_3`, ... collision suffixes instead of retrying them indefinitely.
- Keep value-based redaction working after DPAPI migration retires the plaintext `cookie.txt`, overwrite that file before deleting it, treat `PermissionError` on verification as unretired, and warn in the log when it cannot be retired.
- Cap `HttpClient` and passport response sizes, stop retrying deterministic 4xx responses, and apply the Weibo/Sina-only redirect allowlist to the QR login flow.
- Record `last_error.txt` diagnostics for unexpected image-backup failures, report failures from the archive-folder button and the update notice link, and cap the main log widget at 2000 lines.

## 0.7.0

- Introduce `FORMAT=WEIBO_AI_2` as the AI Analysis Edition layout. Top-level text/comments, repost-chain (`//@`) text with unverified attribution and the reposted source are rendered on separate line types; the platform default repost text is reported as `NO_COMMENT` instead of body text. Quotes or reposts are not automatically treated as the account's own views.
- Order AI records oldest first with file-local `W` numbers, year sections with counts and a closing `END` line, so a reader can cite records and notice a truncated file. Numbers are dense per file and never reveal records excluded by a visibility or custom filter.
- Put yearly composition, monthly record counts, top-level text volume, reposted-author counts and publication locations in the AI header. Authors are grouped by UID when available; name-only groups remain explicitly unverified.
- Stop repeating file-wide constants on every AI record and stop emitting the device, location and engagement of other accounts' reposted posts. `REF=W<n>.OWN` and `REF=W<n>.RT` distinguish reference targets while retaining each occurrence's time, media and content state.
- Show the character count and a rough token estimate of AI outputs in the completion window, and offer an on-demand smaller/split AI variant generator. Generate copies in the background from the existing snapshot, limiting non-SELF complete source bodies and/or splitting by actual rendered size. Verified SELF bodies, top-level text, chains and unverified previews stay intact. Parts prefer month boundaries; indivisible oversized records are preserved and marked. Closing the dialog cancels future commits.
- Sort known-offset times by instant. Offset-free times borrow the archive's default offset for ordering only and retain `TZ?`; all parts use the same sorting calendar while displayed timestamps preserve their source offsets.
- Prefix Unicode-separated RT and repost-chain continuation lines consistently, preventing U+2028/U+2029 from exposing unprefixed source text to line-based readers. Write Markdown with consistent LF endings.
- Keep a post's check-in place when Weibo also reports an IP region. Previously the IP region took over the location field and the place name was dropped from both the text and the metadata. The Full Archive shows it as a check-in field, the AI layout as `AT=`; normalized cache writes advance to schema version 5 for the new field.
- Add the original post link and numeric ID to every Full Archive record, and the source link to reposted originals. Image-backup file names start with the same numeric ID.
- Keep the `WEIBO_AI_1` renderer and its goldens available for comparison; new exports no longer use it.
- Render at the display's real DPI on scaled Windows displays, and keep the main window usable on short screens by scrolling only the settings.
- Follow redirects in the text client only to HTTPS Weibo/Sina hosts, so the saved login cookie is never sent elsewhere.
- Retry responses cut off mid-transfer, keep exporting Markdown when the local normalized cache cannot be written, and report interface callback failures instead of freezing.
- Make image-backup progress checkpoints validate only changed entries, removing a slowdown that grew with the number of images.
- Normalize release ZIP timestamps, including nested runtime ZIPs, to `1980-01-01 00:00:00`; verify local and central headers and inspect compressed files for private path markers.

## 0.6.0

- Add a separate Image Backup tool for local backup of images explicitly returned by the current Weibo timeline response and successfully downloadable, independent of text export.
- Support ordinary still images, GIF and the still component of Live Photo, preserving separate top-level and nested-retweet ownership. Video, card covers, avatars and article media are excluded.
- Verify image signatures, size and SHA256; use atomic file/manifest writes and verify valid existing files before skipping them on rerun.
- Report enumeration gaps when Weibo declares more media than the returned slots contain; do not imply complete historical media coverage or original-upload quality.
- Keep image results independent of text archive success/integrity, with unchanged text cache schema 4 and `FORMAT=WEIBO_AI_1`.
- Keep image CDN requests sequential and credential-free, using verified HTTPS and a fixed Weibo Referer.
- Include the project's LICENSE in the Windows bundle and require it in ZIP verification.

## 0.5.7

- Stop treating high-confidence nested Weibo platform deletion/unavailable tombstones as original author-written text.
- Store recognized tombstones as explicit incomplete content with `text=None`, `text_preview=None`, and no fabricated author body or preview.
- Keep `FORMAT=WEIBO_AI_1`; `PREVIEW_ONLY` remains limited to records with a genuine non-empty timeline preview.
- Preserve normal authored posts with similar wording unless the full nested tombstone structure and exact controlled notice both match.
- Advance normalized cache writes to schema version 4 for explicit `platform_tombstone` semantics.

## 0.5.6

- Use latency-aware sequential request-start pacing to remove redundant planned waiting after slow responses without adding concurrency or relaxing correctness checks.
- In a controlled RECENT-1000 acceptance run with the same post, page, request and long-text workload, fetch time fell from about 108 seconds to about 70 seconds; actual performance varies with long-text density, network and Weibo latency, retries/restrictions, and account history shape.
- Add safe local monotonic performance instrumentation to detailed diagnostics while preserving existing 403/414 handling and 429/432 cooldown behavior.
- Preserve the published 0.5.5 UI presentation and Pac-Man activity indicator.
- Remove the redundant Chinese first-use warning text file from the Windows bundle; README remains the normal usage guide.

## 0.5.5

- Recover from confirmed expired login by requesting a fresh QR scan and restarting the exact frozen export once, from the beginning.
- Keep explicit login expiry separate from security challenges, rate limits, ambiguous responses, and ordinary network failures.
- Preserve existing Markdown snapshots with collision-safe `_2`, `_3`, and subsequent output filenames.
- Reject obvious single-post `/detail/` and `/status/` links when an account UID or homepage is required.
- Check the public GitHub latest-release endpoint once per launch in the background and show a silent, non-modal update notice when a newer stable version exists.
- Add concise Windows first-use guidance to fully extract the ZIP before running the executable and to try a Test Export first.
- Replace developer-oriented normal UI status wording with concise user-facing explanations.

## 0.5.4

- Protect saved Weibo login credentials on Windows with current-user Windows DPAPI instead of leaving the normal saved session as plaintext on disk.
- Safely migrate legacy plaintext login state only after protected round-trip verification, preserving the old credential if migration fails.
- Show an explicit progress message during existing HTTP 429/432 cooldown waits so long rate-limit recovery is not mistaken for a frozen application.
- Keep archive schema, AI format, pagination, export semantics and the accepted 0.5.3 performance profile unchanged.

## 0.5.3

- Speed up sequential timeline retrieval with larger validated page requests and substantially lower healthy-response delays.
- Reduce unnecessary long-text and frequent batch waiting while keeping hydration and pagination sequential.
- Apply meaningful bounded cooldowns only after actual HTTP 429/432 restriction signals; HTTP 403 fails without rapid retry.
- Preserve archive completeness, long-text verification, and all existing fail-closed behavior.

## 0.5.2

- Preserve fetch-time visibility provenance as PUBLIC, FOLLOWERS, FRIENDS, PRIVATE, or explicit UNKNOWN without inferring historical audience settings.
- Make AI Analysis Edition public-only by default, with explicit opt-ins for confirmed restricted visibility categories and local-only filtering from the same frozen Archive.
- Add optional visibility filtering to Custom output while keeping Full Archive complete for all records returned to the authenticated session.
- Keep nested repost visibility semantics uninterpreted in 0.5.2 while retaining structurally valid raw provenance in normalized cache schema version 3.

## 0.5.1

- Replaced the 0.5.0 application icon with a higher-contrast Mini Eater design for better recognition on Windows dark taskbars and small icon sizes.

## 0.5.0-rc.2

- Correct the visible and packaged version label after rc.1 retained the beta.2 internal version string.
- Keep repeated RT references lossless by retaining each occurrence's metadata and re-emitting differing body snapshots.
- Mark verified-empty top-level AI records explicitly with `TEXT=EMPTY`.
- Reject runtime-generated `Archives` directories during release bundle auditing.

## 0.5.0-beta.2

- Preserve source timestamp offsets without exporter-machine conversion and mark offset-free or relative timestamp provenance explicitly.
- Keep missing engagement counts distinct from explicit zero in Full Archive and AI Analysis Edition output.
- Preserve complete empty-body repost relations and their verified metadata instead of dropping the RT block.
- Store optional author UIDs and mark self-reposts only after exact non-empty UID equality.
- Add the defensive `FORMAT=WEIBO_AI_1` contract while removing source-count and source-frequency aggregates.
- Bump normalized cache writes to schema version 2 for timestamp provenance and optional author identity.
- Rename the user-visible AI output to AI Analysis Edition.

## 0.5.0-beta.1

- Added fetch-once multi-output selection for Full Archive, AI Compact, and Custom Markdown.
- Added local Custom filters for original/repost type, OR keywords, and an inclusive date slice.
- Reports Custom matched/fetched counts and timestamps that cannot be evaluated by an active date filter.
- Keeps Full and AI outputs independent from Custom filtering and preserves existing archive-integrity semantics.
- Deferred a separate hashtag filter because the normalized model has no reliable structured hashtag field.

## 0.4.3

- Standardized the Windows Release asset as `WeiboTextArchiver_Windows.zip` while retaining a versioned directory inside the archive.
- Added a direct Command Prompt download example for the latest regular GitHub Release.

## 0.4.2

- Improved AI Compact attribution between account text and repost sources.
- Normalized compact location metadata and strengthened media/incomplete-context rules.
- Renamed GUI actions around the export workflow.
- Reduced the test export from 50 posts to 20 posts.
- Removed stale user-visible V7 wording.

## 0.4.1

### Windows packaging
- Added the first packaged Windows preview and standalone Windows 10/11 x64 build.
- Added an original application icon with Tk and PyInstaller integration.
- Standardized the public product and artifact name as Weibo Text Archiver.
- Cleaned up the public repository presentation and release-facing documentation.
- Preserved existing archive-integrity behavior without adding runtime dependencies.

## 0.4.0 (accepted)

### Incomplete archive semantics
- A long-text node becomes `INCOMPLETE` only when both approved `extend` and `detail` paths independently classify as `no_view_permission_html`.
- Top-level posts and retweeted originals keep independent completeness state, so a complete user comment is retained when only its retweeted original is unavailable.
- Timeline previews are stored separately from complete text and are always rendered as `PREVIEW_ONLY` / unverified content.
- Unknown, mixed, network, rate-limit, authentication, schema, and ID-mismatch failures remain fail-closed.

### Safety and integrity
- Challenge/login markers now take precedence over permission markers during non-JSON classification.
- Confirmed unavailable IDs use a fetch-lifetime negative cache for deterministic repeated references.
- Added a conservative global fail-closed fuse: three consecutive unique unavailable IDs, or more than 20% after five unique long-text acquisitions.
- Archive integrity is calculated from frozen Post nodes through one shared function and remains independent of pagination termination.
- Normalized cache schema is now version 1 and stores stable completeness state without request diagnostics.

### Output and UX
- FULL and AI Markdown explicitly mark incomplete top-level and retweeted content; complete-only output remains byte-for-byte compatible with accepted goldens.
- Successful archives containing incomplete records finish as DONE with an integrity warning in the completion window.
- Added a native `.pyw` GUI entry point without a persistent console; console launch remains available for diagnostics, and GUI version text derives from one version source.

## 7.0.0-alpha3 (accepted)

### Export choices
- Added full archive, AI compact, and custom content presets.
- Resolve each GUI selection to an immutable `ExportOptions` snapshot before the worker starts.
- Custom output can hide post source/device, post location, and engagement counts, and can use minute or date-only timestamps.
- Dates and post body text remain mandatory; the same policy applies to top-level and retweeted posts.
- Each task now produces one selected primary Markdown file while the normalized cache remains complete.

### UX
- Added a compact secondary settings window instead of exposing many low-level checkboxes in the main window.
- Replaced the passive completion message with explicit Open File, Open Export Folder, and Close actions.
- Windows launching uses `os.startfile` only after an explicit click and is isolated behind a testable helper.

### Compatibility and safety
- The accepted Alpha2/V5 full and AI renderer defaults remain byte-for-byte covered by their original golden files.
- Added separate Alpha3 full, AI, and custom-minimal golden files.
- Export writes use a unique task-owned temporary file; cancellation or failure never deletes an existing final path.
- No runtime dependency, TLS, network, parser, pagination, or long-text behavior changed.

## 7.0.0-alpha2

### Long-Weibo diagnostics
- Preserve a separate structured, redacted outcome for the `statuses/extend` and mobile-detail full-text attempts.
- Report only host/path, HTTP status, Content-Type, byte count, safe JSON keys and expected-field metadata.
- Removed response-body excerpts from non-JSON exceptions.
- Added regression coverage for the real HTTP 200 no-view-permission response, schema failures and embedded-status ID mismatches.
- Full-text failure remains fail-closed; truncated timeline text is never used as a fallback.

### Windows acceptance fixes
- Trial/recent ranges stop after the requested number of non-pinned timeline candidates instead of fetching an extra page-sized cushion.
- Progress distinguishes accepted timeline candidates from final selection and reports the non-pinned crawl frontier.
- Expanding runtime details grows the Tk window within the current monitor work area; collapsing restores the compact geometry.

## 7.0.0-alpha1

### Architecture
- Removed runtime `weibo-crawler` download/install/execute chain.
- Added standard-library `HttpClient`.
- Added `raw JSON -> parser -> frozen dataclass -> exporter` boundary.
- Added normalized local archive cache.
- Added tiny task state machine plus generation guard.

### Reliability
- Long text fails closed if full content cannot be proven.
- Unknown non-empty timeline cards fail closed instead of masquerading as end-of-history.
- Missing engagement values stay `None` in the model rather than becoming zero.
- Output files are written through temporary files before replacement.
- Cancellation invalidates stale worker events immediately.

### UX
- New Precision Utility GUI.
- Collapsed technical log by default.
- Trial 50 / recent N / since-date / full snapshot.
- Range and snapshot semantics embedded in filenames and file headers.
- Progress includes post count, pages and oldest reached date.

### Security
- No runtime GitHub code download.
- No runtime pip install.
- No browser automation.
- Standard TLS verification stays enabled.
- Credential redaction retained.

### Intentionally deferred
- DPAPI credential storage.
- Resumable full crawl.
- Incremental update.
- Final AI token-format revision.
- PyInstaller onedir / Authenticode release build.

### Pre-release fail-closed hardening
- Unknown `ok=0` JSON responses are no longer misclassified as a natural end of timeline when a challenge URL is absent.
- Early termination on `since_date` requires all timestamps on the page to be parseable; records with unknown dates are retained and crawling continues.
- Expanded regression test suite to 15 checks.

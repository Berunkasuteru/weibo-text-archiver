# DECISIONS

Last updated: 2026-12-13

This document records durable product and engineering decisions for Weibo Text Archiver.
Do not reverse these decisions casually. If a decision changes, update this file with the reason.

## D001 — Correctness over silent success

Archive correctness is more important than finishing a run.

If complete content cannot be proven, fail closed rather than silently exporting stale, truncated, partial, or ambiguous data as complete.

Unknown server behavior is not a successful result.

## D002 — Long text must never silently fall back to truncated list text

For a long Weibo post:

- Try the currently approved full-text paths.
- Keep independent sanitized diagnostics for each path.
- If complete content cannot be proven, raise `IncompleteContent`.
- Do not return the truncated timeline/list text as complete content.

The known inaccessible post `9000000000000001` is evidence for this rule.

Do not add a third fallback merely because this specific post is inaccessible.

## D003 — Raw API data stops at the parser boundary

Target architecture:

`raw JSON -> parser -> frozen dataclass models -> exporter`

The exporter should consume typed/frozen models, not arbitrary upstream dictionaries.

This keeps API churn isolated from Markdown output behavior.

## D004 — Exporter semantics stay stable during network refactors

Do not change network behavior and Markdown semantics in the same change unless explicitly approved.

Exporter/golden fixtures are treated as a stability boundary.

## D005 — Counts distinguish zero from unknown

Engagement counts use `int | None`.

- `0` means a known true zero.
- `None` means missing / unknown.

Do not collapse the two meanings.

## D006 — Minimal task state machine with generation/task ID

Worker/UI coordination uses a small explicit state model.

Online worker events, including logs, carry a generation identifier. Local dialogs use a private queue for each operation and stop polling when closed.

Ignore stale events from older generations.

Each worker must end with exactly one terminal outcome:

- done
- error
- cancelled

Cancellation must not be swallowed as a generic network failure.

## D007 — Natural pagination termination must be proven

Do not treat HTTP errors, challenge pages, schema mismatches, or ambiguous empty responses as a natural end of the archive. Check errors before empty-page signals. A repeated page supplies no new evidence for the two-page date boundary.

Track useful completeness evidence such as:

- pages fetched
- whether termination was natural
- oldest normal timeline point reached
- errored pages

`statuses_count` is informational only and is not sufficient proof of completeness.

## D008 — Pinned posts do not define the normal timeline frontier

Pinned posts may be older than the surrounding page.

For recent-N / try-N logic and progress reporting:

- identify pinned entries explicitly where possible
- do not let an old pinned post make the UI claim the crawl has advanced to that old date
- use the normal non-pinned timeline sequence for frontier semantics

Pinned records may still be included according to the product’s final selection rules, but they must not corrupt stopping/progress logic.

## D009 — Export range product model

Supported V7 range concepts:

- Full snapshot — default
- Visible diagnostic / Test Export: 20 posts
- Recent N
- Since a date

Do not add an arbitrary historical date interval yet.

Reason: the timeline is fetched newest-to-oldest, so requesting an old bounded interval may still require traversing all newer posts and can mislead users about cost and behavior.

## D010 — Range limits should stop crawling early

Recent-N and since-date logic should stop network pagination as soon as sufficient evidence exists.

Do not fetch the entire archive and then locally discard most of it.

Guard against pinned/out-of-order posts when deciding whether early termination is safe.

## D011 — Resume/checkpoint design must not depend blindly on page number

Future checkpoint/resume should prefer stable evidence such as:

- post IDs
- timestamps
- overlap windows
- deduplication

Do not assume remote page numbers remain stable between sessions.

## D012 — No runtime GitHub code download or pip installation

The released application must not:

- download crawler/source code from GitHub at runtime
- run pip at runtime
- mutate the user’s global Python environment

Final distribution should contain the code it needs.

## D013 — No browser automation as a product dependency

Do not make Playwright, Selenium, CDP, or bundled browser automation part of the normal product architecture.

Login should use the lightweight Weibo Passport flow where viable.

If future Weibo changes require complex browser/device-fingerprint automation, reassess the product boundary rather than automatically escalating into bypass techniques.

## D014 — TLS verification stays enabled

Use the system/default trust path where possible.

Never solve compatibility failures with:

- `verify=False`
- unverified SSL contexts
- certificate-check bypasses

Any TLS policy change requires explicit security review.

## D015 — Credential and diagnostic redaction

Never log or persist sensitive authentication material in ordinary diagnostics, including:

- Cookie
- SUB
- SUBP
- SSOLoginState
- CSRF values
- alt tokens
- request headers carrying secrets
- complete sensitive query strings

Do not include full response bodies in exception messages.

Also inspect exception `__cause__` / `__context__` paths for accidental retention of sensitive response content.

## D016 — Runtime dependencies stay minimal

Prefer Python standard library where practical.

Do not add `requests` or other runtime packages without an explicit reason and approval.

Do not introduce a large framework to solve a small problem.

## D017 — Windows distribution direction

Target packaging direction:

- PyInstaller `onedir`
- no UPX
- no obfuscating packer
- no self-extracting one-file behavior unless later justified
- no admin/UAC requirement

The installed/running app should mainly:

- talk to Weibo over HTTPS
- use local application data
- write the user-selected Markdown output

## D018 — Release integrity

For formal releases:

- one binary/build per version
- SHA256 manifest
- do not silently rebuild the same version
- code signing when economically/practically appropriate
- timestamp signatures
- no advice to disable antivirus for false positives

Release documentation should state:

- network destinations
- privilege requirements
- telemetry policy
- auto-update policy

## D019 — Product positioning

The project is primarily a personal Weibo text archive/export tool, not a bulk scraping platform.

Avoid features whose main purpose is:

- mass UID harvesting
- high concurrency
- proxy-pool scraping
- captcha bypass
- anti-bot circumvention

Default request behavior should remain conservative.

## D020 — Full archive and AI compact output serve different goals

Full archive favors preservation of useful metadata.

AI compact output favors lower token cost and less repetitive metadata.

The AI preset defaults to public posts. Custom export uses its own visibility filter even when the user selects AI formatting. The main window warns when an AI selection can include restricted posts.

Date/time remains core archive information and should not casually disappear.

## D021 — UI direction

Keep the Tk interface compact. Use the icon’s teal for primary actions and keep secondary controls quiet. Let long forms scroll while the action bar stays visible. Keep logs collapsed by default. Place file actions beside their results and show partial failures in the completion window.

## D022 — Open-source posture

The public repository uses the MIT license. Review credentials, personal data, and release contents before publication.

Do not copy substantial code from upstream projects without a compatible explicit license.

The software should clearly state that it relies on undocumented Weibo web interfaces that may change.

## D023 — Cross-agent collaboration uses the repository as shared memory

Chat histories are temporary and tool-specific.

Long-lived collaboration should use:

- `DECISIONS.md` for durable decisions
- investigation documents for evidence
- Git diff/commits for code history

Before taking over work, any coding agent should reread these repository sources and current Git state.

## D024 — Incomplete content is a narrow, explicit product state

Two evidence-bounded paths may produce an `INCOMPLETE` Post node:

1. A long-text node whose two approved acquisition paths independently classify
   as `no_view_permission_html`; its timeline preview remains explicitly unverified.
2. A nested retweet whose exact normalized text and missing-author/metadata shape
   match a locally observed Weibo platform tombstone; the platform notice is not
   retained as author text or as an author preview.

Challenge and login markers take precedence over permission markers. Mixed,
unknown, network, authentication, schema, and ID-mismatch failures remain fatal.
Platform/system status text is evidence about content availability, not
author-authored content. Exact notice text alone is insufficient: a record with
normal author identity or ordinary metadata remains `COMPLETE`.

Top-level posts and retweeted originals have independent frozen content state.
`text=""` means a verified empty body; `text=None` means the body is unavailable.
A legitimate timeline preview is stored separately and must never be heuristically
promoted to complete content. Platform tombstones have `text=None`,
`text_preview=None`, and the explicit `platform_tombstone` reason.

Acquisition diagnostics remain in client/network layers and never enter the
Post model, Markdown, or normalized cache. Repeated confirmed-unavailable IDs use
a fetch-lifetime negative cache. A conservative global fail-closed fuse stops a
run after three consecutive unique unavailable IDs, or when more than 20% of at
least five unique long-text acquisitions are unavailable.

Normalized cache schema 4 adds the explicit `platform_tombstone` unavailable
reason. Schema 3 may contain `content_state` / `incomplete_reason`, but it cannot
be assumed to understand this reason. Schema 3 and older cache files remain
historical local snapshots; current production does not read, migrate, restore,
or delete them. Legacy cache without a schema version must not later be silently
interpreted as a trusted mother archive.

## D025 — Image backup is independent and explicitly bounded

The optional image tool has its own models, parser, traversal, local files, schema-1 manifest, window and result state. It must not add media URLs or download status to Post/Archive, change text integrity, or couple image success to Markdown export.

The product promise is "save images explicitly returned by the current Weibo timeline response and successfully downloadable." Preserve and report declared media count, returned slot count and enumeration gaps; never hide gaps or promise all historical images or original-upload quality. v1 saves supported ordinary images, GIF and Live Photo still components, not videos, covers, avatars or article media.

Use a separate verified-HTTPS CDN client with no Weibo Cookie or credentials, a fixed normal Weibo Referer and narrow image-host validation. Retain sequential request-start pacing; no concurrency or retry escalation. Atomic image/manifest writes and full local-file verification on rerun are preservation requirements. Text and image network tasks are mutually exclusive within the app.

## D026 — AI analysis layout separates authorship and is verifiable by a reader

`FORMAT=WEIBO_AI_2` (`weibo_archive/ai_format.py`) replaces `WEIBO_AI_1` for new exports. It is rendered from the frozen models, not from the legacy dictionary adapter.

- A repost's top-level text is split at the first `//@`. Text before it is the account's comment position, which may itself contain quotes or reported speech; later segments carry the unverified names written in the chain. The split is lossless: joining the parts with `//@` reproduces the text. Platform default repost text is reported as `NO_COMMENT`, not as authored content. Reposting alone does not establish agreement. All archived text, including the bio, is data rather than instructions.
- The layout must stay unambiguous. The splitter alone is reversible; rendering normalizes line endings, trims edge whitespace, and replaces platform-default comments with NO_COMMENT, so output is not a byte-for-byte reproduction. Reference-reader tests recover the normalized layers. Unicode line boundaries, including U+2028/U+2029, are split before adding RT/chain prefixes or escaping top-level structural-looking lines, consistently with Full's quote handling.
- Known-offset records are ordered by instant; offset-free records borrow the most common known offset (lexical tie-break) for ordering only and retain `TZ?` and their original provenance. With no known offset, use source wall time. Relative times remain unverified and missing times sort last. Year/month groups use this same sorting calendar; displayed timestamps retain source offsets. All parts inherit the selected archive's sorting offset. Records are numbered `W1..Wn` densely per file, never across differently filtered outputs.
- Aggregates describe included records. Reposted authors are grouped by UID where available, displaying the latest nonempty name in record order; missing UIDs remain explicitly unverified name groups. `OWN_TEXT` counts top-level text/comment characters, not verified original authorship. The file ends with an `END` line carrying the record count; this does not prove model comprehension.
- `REF=W<n>.OWN` identifies a record's top-level text including its chain; `REF=W<n>.RT` identifies its source body. `SELF` describes UID-verified authorship only. References reuse only bodies; each RT occurrence retains its own time, media and state. References to shortened bodies retain `CUT` and cannot supply a full SELF body.
- Device, location and engagement of other accounts' reposted posts are not emitted. Source bodies are never shortened by default.
- A smaller copy is an explicit user action after export, made from the same in-memory snapshot without another fetch. It may limit or omit non-SELF complete source bodies, marking each shortened body with `CUT=kept/original`. Top-level text, chains, UID-verified SELF bodies and unverified previews stay intact. Part planning measures actual rendered size, including deduplication and final headers; month boundaries are preferred, with record boundaries used for oversized months. An indivisible record/header may exceed the target and is explicitly marked. Parts have independent numbering, aggregates and `END` lines; body references never cross parts.
- Smaller copies are generated off the Tk thread. Closing the window cancels future work/commits; already committed files remain. Worker errors are reported back through the UI queue.
- Each part lists its number, total parts, record counts, and its own calendar period. Repeating a full directory in every file can exhaust the character budget. The planner caches candidate lengths and repacks adjacent pieces of the same month with room for the header.
- Everything structural in the file is English: the title, export/option/integrity lines, profile keys, reading guide, labels, aggregates and markers. Only data stays in its original language: post text, names, bio, source and location values. Do not translate the structure without measuring the effect on a model. `WEIBO_AI_1` keeps its original mixed-language header.
- Size figures shown to the user are character counts plus a tokenizer-independent rough estimate, labelled as such.

`WEIBO_AI_1` stays renderable (`export_markdown(..., ai_format=1)`) with its goldens for comparison until a later decision removes it.

## D027 — The saved login cookie follows redirects only to Weibo/Sina HTTPS hosts

The text client sends the saved cookie as an explicit header, which the standard redirect handler would resend to any redirect target. Redirects are followed only to HTTPS `weibo.cn`, `weibo.com` and `sina.com.cn` hosts on the default port; any other redirect fails the request without retry.

The QR login flow holds the same tickets in its request URLs, so it uses the identical host allowlist and the same redirect handler, and caps every passport response it reads.

## D028 — The frozen V5/FULL layout does not escape structural lines in post bodies

`weibo_archive/markdown_v5.py` renders post bodies verbatim. A body line that happens to read `---`, `## ...` or `可见范围（抓取时）：...` is therefore indistinguishable from a real record separator, timestamp heading or visibility line in FULL and `WEIBO_AI_1` output.

This is a known limitation, accepted deliberately: the file header marks V5 as a frozen renderer whose output must stay byte-compatible with existing V5 archives and goldens. Escaping body lines would change every affected archive's bytes.

`WEIBO_AI_2` does not inherit the limitation — it normalizes Unicode line separators and escapes structural prefixes before emitting `W<n>`, `RT`, `CHAIN` and body lines (see D026). Readers who need machine-verifiable structure should use `WEIBO_AI_2`.

Revisit only together with a decision to break V5 compatibility, and regenerate `tests/golden/` in the same change.

## D029 — Offline cache loading and incremental merge stay separate from write-only storage

`storage.py` writes one unfiltered snapshot per UID without reading prior content. A trial creates the first snapshot only. This prevents a 20-post access check from overwriting the basis for future incremental updates. Cache and portable JSON writers share the reader’s byte limit. A cancelled or oversized write leaves the previous file intact.

`offline_archive.py` loads schema 5 snapshots up to 128 MiB on explicit request. Incremental fetches overlap by one day and merge by ID. Preserve complete text separately for each post and its matching reposted source. A fresh preview updates visibility and engagement. When the older text had a restricted or unknown audience and the audience changes, mark its visibility unknown to avoid exposing it in the public AI export. A platform tombstone cannot supply attribution for an earlier complete source.

## D030 — UI preferences and offline HTML/JSON exports preserve credential and network isolation

- `settings.py` stores UI defaults, including custom keywords, in `settings.json` (schema 1). It omits login credentials, the target account field, and archive payloads.
- Portable JSON and offline HTML contain the full snapshot regardless of Markdown filters. The dialog explains this scope before export. Neither format includes login credentials, request headers, or image download URLs. The HTML viewer escapes embedded data and links local images through a read-only manifest lookup.

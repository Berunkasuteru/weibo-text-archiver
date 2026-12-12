# Weibo Text Archiver

A local-first Windows desktop utility for saving Weibo timelines as Markdown, searchable HTML, or JSON. Fetch once, choose several outputs, and reopen the snapshot offline. Image backup runs separately.

**[Download for Windows](https://github.com/Berunkasuteru/weibo-text-archiver/releases/latest)** · [Changelog](CHANGELOG.md) · [Privacy and security](docs/SECURITY.md)

## First export

1. Download `WeiboTextArchiver_Windows.zip` and compare its SHA-256 with the release notes or `SHA256.txt`. Extract the entire ZIP. Keep the `_internal` folder beside `WeiboTextArchiver.exe` and launch the executable.
2. Select **扫码登录 / 更新** and scan the Weibo QR code. Use **填入我的账号** for your own timeline, or enter a numeric UID or profile URL. Text export also accepts nickname and vanity links.
3. Try **测试导出** (Latest 20 posts) to check access. Starting with v0.10.0, a trial preserves the account’s existing snapshot and creates one only if none exists.
4. For a regular export, choose all accessible posts, the latest N, or a start date. Pick the outputs and folder, then select **开始导出 →**.

Weibo’s undocumented web interfaces can change. A full snapshot covers what the signed-in account can access. The app marks unavailable text and unverified previews, and stops when it cannot establish that pagination ended correctly.

## Choose an output

| Goal | In the app | What you get |
| --- | --- | --- |
| Read the Full Archive | **完整归档** | Markdown with timestamps, visibility, engagement, and reposted sources |
| Prepare the AI Analysis Edition | **AI 分析版** | Public top-level posts by default, with comments, repost chains, and sources separated in `WEIBO_AI_2` |
| Select posts or fields | **自定义导出** | Markdown with independent filters for keywords, dates, visibility, and post type |
| Keep a portable snapshot | **导出 JSON / HTML 图文版…** | Structured JSON (`*_结构化备份.json`) or searchable HTML (`*_图文浏览版.html`) with local image links |
| Save images | **图片备份…** | Photos, GIFs, Live Photo stills, and a resumable `WeiboImages_<UID>/manifest.json` |

**Check visibility before sharing.** Custom AI layouts use the custom filters. Enable **按可见范围筛选** and select only **公开** for public posts. JSON and HTML always include the entire snapshot. Keep the linked images with the HTML file.

## Reuse a snapshot

Open **离线缓存…** and choose a local snapshot or **打开 JSON 备份…**. Re-export Markdown, create AI volumes, or generate JSON and HTML offline. The app reads and writes schema 5 snapshots up to 128 MiB.

**增量更新** fetches from one day before the latest post and merges by post ID. A regular fetch replaces the account’s cached snapshot. Save a portable JSON copy to keep a particular version.

### Fit an AI file to a context window

Start with full sources. Repeated copies of the same source already share a reference. If many different long sources dominate the file, **生成更小的 AI 版…** can limit each to 400 or 150 characters. Comments, repost chains, and UID-confirmed self-reposts stay intact.

To keep all text, split by character count. Each part has its own record numbers, references, and final `END` line. Its header alone can exceed 2,000 characters. Very small targets can produce one file per post. Oversized records stay intact. Token counts are estimates.

## Privacy · No Built-In LLM

AI export writes a local file. Any upload to an AI service is initiated solely by you. Windows protects the saved login with DPAPI. Preferences, including custom keywords, and cached posts remain on disk after you clear the login.

The app uses HTTPS for Weibo, downloads images without login cookies, and checks GitHub once at startup for a newer release. It collects no telemetry and installs no updates.

## Run from source

Use Windows 10 or 11 with Python 3.10+ and Tk. The repository includes `qrcode` for login.

```powershell
python -m weibo_archive.app
```

Run the offline checks in a desktop session.

```powershell
python tests/run_tests.py
python tests/test_image_core.py
python tests/test_image_ui.py
```

[Architecture and build](docs/ARCHITECTURE.md) · [Decisions](docs/DECISIONS.md) · [Source notes](docs/SOURCE_NOTES.md) · [Third-party notices](vendor/THIRD_PARTY_NOTICES.txt) · [MIT license](LICENSE)

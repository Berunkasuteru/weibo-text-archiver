# Security model

## What leaves the computer

| Action | Destination | Data sent |
| --- | --- | --- |
| Sign in and fetch a timeline | Weibo and Sina over HTTPS | QR login requests, session credentials, account and post identifiers |
| Download images | `wx<digits>.sinaimg.cn` over HTTPS | Image requests with a fixed Weibo Referer and no login credentials |
| Check for updates | GitHub’s public latest-release API | One unauthenticated request per launch with no Weibo account or archive data |

TLS certificate verification stays enabled. The text and QR login clients allow redirects only to HTTPS hosts under `weibo.cn`, `weibo.com`, and `sina.com.cn` on the default port. The image client rejects redirects, uses no cookie jar, and checks download size, signature, and MIME type.

The app uses no browser automation or telemetry. A failed update check is silent. The app never downloads or installs updates automatically. AI export runs locally without calling a model.

## Login and diagnostics

Windows DPAPI protects `%LOCALAPPDATA%\WeiboTextExporter\credential.dat` for the current Windows user. Software running as that user may still access the login. Keep credential files private.

The app verifies a protected copy before retiring a legacy plaintext `cookie.txt`. It preserves the original if migration fails. Source runs outside Windows use plaintext storage.

Diagnostics redact known cookie fields such as `SUB`, `SUBP`, and `SSOLoginState`, CSRF values, and token-like query parameters. Review `last_error.txt` for personal data before sharing.

## Local data

Clearing the login leaves preferences, caches, images, and exported files in place. DPAPI protection for the login does **not** encrypt these files.

| File | Contents |
| --- | --- |
| `settings.json` | Output folder, range, selected formats, visibility settings, and custom filter keywords. The app has no saved target UID or cookie field here. |
| `v7_cache/<uid>/last_success.json` | One normalized snapshot per account, including text, previews, visibility, timestamps, and locations |
| Markdown, portable JSON, and HTML | Profile and post content, which may include personal information. JSON and HTML include all records in the snapshot. |
| `WeiboImages_<UID>/` | Image files with possible embedded metadata, plus a manifest of local paths, content hashes, and results |

The cache and settings live under `%LOCALAPPDATA%\WeiboTextExporter`. A regular fetch replaces the snapshot for that UID. Starting with v0.10.0, trials preserve an existing snapshot. In v0.9.0 they replace it.

Use **离线缓存…** to open a cache or portable JSON file explicitly. Both formats have a 128 MiB limit. The reader requires schema 5, a fetch range, a termination reason, valid timestamp provenance, and unique top-level post IDs. Only readable snapshots appear in the table. Open a JSON file directly to see validation errors.

Visibility filters apply to top-level posts. The AI preset defaults to public posts. Custom export includes all audiences unless its own visibility filter is enabled. A public repost can include quoted source text whose audience is unknown. Check that text before sharing. Labels reflect fetch-time information. Filtering Markdown leaves the underlying snapshot intact.

The JSON writer omits request headers, cookies, media download URLs, and acquisition diagnostics. The offline HTML viewer escapes profile text and embedded JSON and uses local image links. It reads a matching schema 1 manifest without changing it, and rejects absolute paths and paths that resolve outside the selected image directory. Keep the images with the viewer when moving an archive.

## Permissions

The application runs without administrator privileges. It installs no service and makes no firewall changes.

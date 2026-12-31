<h1 align="center"><img src=".github/assets/header.svg" width="100%" alt="Media Downloader: Video and audio through Telegram" /></h1>

<div align="center">


**An async, multi-engine Telegram bot for downloading videos, audio, albums, documents, and HD avatars in full original quality from 1,000+ platforms — with cookie-less YouTube datacenter bypass, TeraBox/DiskWala cloud support, and automatic multi-part splitting.**

[![Release](https://img.shields.io/badge/Release-v2.10.0-blue.svg?style=for-the-badge)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-53%20Passed-brightgreen.svg?style=for-the-badge)](test_downloader.py)
[![Telegram Bot API](https://img.shields.io/badge/Telegram_Bot_API-21.0%2B-2CA5E0.svg?style=for-the-badge&logo=telegram&logoColor=white)](https://github.com/python-telegram-bot/python-telegram-bot)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED.svg?style=for-the-badge&logo=docker&logoColor=white)](docker-compose.yml)
[![License](https://img.shields.io/badge/License-MIT-green.svg?style=for-the-badge)](LICENSE)

<p align="center">
  <a href="#-key-capabilities">Capabilities</a> •
  <a href="#-youtube-datacenter-bypass-stack">YouTube Bypass</a> •
  <a href="#-supported-platforms">Platforms</a> •
  <a href="#-system-architecture">Architecture</a> •
  <a href="#-quick-start--fork-setup">Quick Start</a> •
  <a href="#-configuration-reference">Configuration</a> •
  <a href="#-commands">Commands</a> •
  <a href="#-production-deployment">Deployment</a>
</p>

</div>

---

## Start here

**Use it**

Run your own bot with a token from [@BotFather](https://t.me/BotFather).

**Get the code**

```bash
git clone https://github.com/rahilanw4r/universal-media-downloader-bot.git
cd universal-media-downloader-bot
```

Then follow "Quick Start".

## 🌟 Overview

**Universal Media Downloader** is built for reliability on cloud hosts. Instead of failing when YouTube blocks datacenter IPs or Telegram rejects files larger than 50 MB, it pairs **specialized multi-tier extractors**, an **in-process Node 24 BotGuard PO-token provider**, **federated proxy relays (Cobalt, Piped, Invidious)**, and **lossless FFmpeg / binary chunk splitting**.

* **Zero artificial size ceilings:** Oversized videos, MP3s, archives/documents, and up to 50-item albums are split or batched automatically instead of failing.
* **Group & reply workflows:** Supports `/dl [360|480|720|1080] <url>`, replying to links (including media captions) with `/dl`, `/mp3`, or `/pfp`, and concurrent multi-link dispatch (up to 3 URLs per message).
* **Privacy-clean & fork-ready:** Internal diagnostics, stats, server limits, and cookie/env controls stay strictly **Admin-only**, while branding, contact links, and optional Community gate settings are controlled via `.env`.

---

## ✨ Key Capabilities

| Capability | Implementation |
|---|---|
| 🛡️ **5-Engine Cookie-Less YouTube Stack** | `yt-dlp` (`EmbeddedBotGuardPTP` + Deno/Node EJS) → `pytubefix` → `Cobalt` → `Piped` Federated Proxy → `Invidious local=true` Proxy |
| 🚀 **Up to 2,000 MB (2 GB) Uploads** | Auto-detects or manages self-hosted `telegram-bot-api` (`LOCAL_BOT_API_URL` + zero-copy local mode) |
| ✂️ **Automatic Splitting & Batching** | Splits oversized **videos** (`-c copy`), **audio** tracks, and **documents** (`.part001+`), and batches up to **50-item carousels** (10 per Telegram album) |
| ☁️ **Smart TeraBox & DiskWala Engine** | Cookie-less TeraBox HLS (`/share/streaming`) + dynamic worker gateway + `ndus` support; DiskWala `temp_info` metadata guard + custom/public resolver fallback |
| 📸 **Deep Instagram & Social Recovery** | SaveInsta (`curl_cffi chrome124`) + Cobalt + `Instaloader` + `gallery-dl`; preserves lossless 1080p HD avatars without artificial upscaling |
| 🐦 **Resilient X (Twitter) Extraction** | Expands `t.co` links; cascades through `fxTwitter`, `vxTwitter`, Twitter Syndication `mediaDetails`, and `yt-dlp` (plus MP3 extraction) |
| 👤 **HD Profile & Avatar Downloader** | Fetches full-res profile photos across Instagram, YouTube, TikTok, X, Threads, Reddit, Pinterest, Telegram, and GitHub via `/pfp`, link, or `@username` |
| 🔒 **Community Gate & Role Separation** | Optional force-subscribe Community gate (`FORCE_SUB_CHANNEL` + `FORCE_SUB_LABEL`) with instant inline verification; public UI stays clean and keeps telemetry Admin-only |

---

## 🔓 YouTube Datacenter Bypass Stack

Cloud hosts (Render, Railway, AWS, GCP) routinely hit *"Sign in to confirm you're not a bot"* on YouTube. The bot routes around this automatically without needing cookies:

```mermaid
flowchart LR
    U["📺 YouTube / Shorts / Music URL"] --> N["URL Normalizer & Video ID Extractor"]
    N --> E1["1️⃣ yt-dlp + EmbeddedBotGuardPTP + Deno/Node EJS"]
    E1 -->|"Blocked / Failed"| E2["2️⃣ pytubefix (VISION_OS, ANDROID_VR, BotGuard PO Token)"]
    E2 -->|"IP Blocked"| E3["3️⃣ Cobalt External Relay Pool"]
    E3 -->|"Unavailable / Login Req"| E4["4️⃣ Piped Federated Proxy (Range + Origin/Referer)"]
    E4 -->|"Unavailable"| E5["5️⃣ Invidious local=true Proxy (Dynamic Nodes)"]
    E1 & E2 & E3 & E4 & E5 --> OUT["✅ Native MP4 (+faststart) or 192k MP3"]
```

Optional overrides (`YOUTUBE_PROXY`, `PIPED_API_URL`, `INVIDIOUS_API_URL`, `COBALT_API_URL`, `COBALT_API_KEY`) can be added in `.env` at any time without code edits.

---

## 🌐 Supported Platforms

| Platform | Content Types | Extraction Stack | Highlights |
|---|---|---|---|
| **YouTube & YT Music** | Videos, Shorts, Live VODs, Audio | `yt-dlp` + BotGuard POT, `pytubefix`, `Cobalt`, `Piped`, `Invidious` | Native up to 4K/60fps MP4 (`+faststart`), 192k MP3 with artwork |
| **Instagram** | Reels, Posts, Carousels, Stories, PFPs | SaveInsta (`curl_cffi`) + Cobalt + `Instaloader` + `gallery-dl` | Up to 50 carousel slides in 10-item batches; native 1080p HD avatars |
| **X (Twitter)** | Videos, GIFs, Photos, `t.co` links | `fxTwitter` + `vxTwitter` + Syndication API + `yt-dlp` | Bitrate-aware variant selection, `orig` photos, video-to-MP3 |
| **TikTok** | Videos, Slideshows, Audio | Direct TikTok resolvers + `yt-dlp` | Clean watermark-free streams & dedicated MP3 extraction |
| **Reddit** | Videos (`v.redd.it`), Galleries, Photos, Audio | Native JSON API (multi-host) + FFmpeg DASH sync | Automatic video/audio muxing, HTML-guard protection, gallery albums |
| **Threads & Pinterest** | Posts, Videos, Photos, Pins, `pin.it` | `yt-dlp` (`curl_cffi`) + `pinterest-downloader` + `gallery-dl` | Supports `threads.net` / `threads.com` and shortlinks |
| **TeraBox & Mirrors** | Shared videos, folders, archives, images | Stateful `/api/shorturlinfo` + `/share/streaming` HLS + Worker Gateways | Works cookie-less on video streams; optional `ndus` cookie for direct `dlink` |
| **DiskWala** | Shared videos & media files | `udapi.diskwala.com` metadata + custom proxy / public gateways | Instant dead-link detection; supports `DISKWALA_API_URL` (`fileInfo` / direct JSON) |
| **Web & 1,000+ Sites** | Direct images/media, OpenGraph news pages, Vimeo, Twitch, Facebook, etc. | `yt-dlp` + `gallery-dl` + OpenGraph/Pillow | Content-type image detection and automated Pillow sanitization |

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    IN["📩 Incoming Update / Command"] --> GUARD{"Auth, Community Gate & Concurrency Semaphore"}
    GUARD --> ROUTE{"URL Classifier & Normalizer"}

    ROUTE -->|"Profile / /pfp"| PFP["👤 HD Avatar Resolver"]
    ROUTE -->|"TeraBox / DiskWala / Direct Files"| CLOUD["☁️ Cloud & Direct Stream Gateways"]
    ROUTE -->|"Instagram / X / TikTok / Reddit / Threads"| SOC["🌐 Multi-Tier Social Extractors"]
    ROUTE -->|"YouTube / 1,000+ Sites"| YT["⚡ 5-Engine YouTube / yt-dlp Core"]
    ROUTE -->|"News / Editorial"| ART["📰 OpenGraph Article Extractor"]

    PFP & CLOUD & SOC & YT & ART --> PKG{"Size > Active Server Limit?"}
    PKG -->|"Video"| VSPLIT["✂️ FFmpeg Keyframe Segmenter"]
    PKG -->|"Audio"| ASPLIT["🎵 FFmpeg Audio Segmenter"]
    PKG -->|"Document / Archive"| DSPLIT["📦 Binary Chunk Splitter (.part001+)"]
    PKG -->|"Album (<=50 items)"| BATCH["🖼️ 10-Item MediaGroup Batcher"]
    PKG -->|"Within Limit"| SEND["📤 Telegram Delivery Engine"]

    VSPLIT & ASPLIT & DSPLIT & BATCH --> SEND
    SEND --> UI["✨ Delivered + Interactive Action Controls"]
```

---

## ⚡ Quick Start & Fork Setup

### Prerequisites

* **Python 3.11+** (tested on Python `3.11` & `3.12`)
* **FFmpeg** on system `PATH` (e.g. `sudo apt install ffmpeg`) — `imageio-ffmpeg` is also bundled as a fallback
* A Telegram Bot Token from [@BotFather](https://t.me/BotFather)

### 1. Fork, Clone & Install

```bash
# Fork this repository on GitHub, then clone your fork:
git clone https://github.com/<your-username>/<your-repo>.git
cd <your-repo>

python3 -m venv venv
source venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt
```

### 2. Configure `.env` for Your Own Bot

```bash
cp .env.example .env
```

Set the core variables for your instance:

```env
TELEGRAM_BOT_TOKEN=123456789:ABCDefGhIJKlmNoPQRsTUVwxyZ
ADMIN_ID=123456789
ADMIN_USERNAME=@YourHandle

# Optional: Force-subscribe Community gate (set empty or "none" to disable)
# Note: Make your bot an Admin in the target channel so get_chat_member works.
FORCE_SUB_CHANNEL=@YourChannel
FORCE_SUB_LABEL=Community

# Optional: Disable or customize promo channel buttons & donation link
PROMO_CHANNELS_ENABLED=false
BUYMEACOFFEE_URL=
```

### 3. Run Locally

```bash
python3 bot.py
```

On startup, `bot.py` binds a lightweight `/health` server to `$PORT` (default `8080`) and automatically registers separate **user** and **admin** command menus in Telegram.

---

## ⚙️ Configuration Reference

All settings are configured via environment variables or `.env`:

| Variable | Default / Example | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | *Required* | Bot token from [@BotFather](https://t.me/BotFather) |
| `ADMIN_ID` | *Empty* | Comma-separated Telegram user IDs allowed to run Admin commands |
| `ADMIN_USERNAME` / `ADMIN_LINK` | `@YourHandle` | Developer handle and contact URL shown on `/admin` and `/start` |
| `ALLOWED_TELEGRAM_USER_IDS` | *Empty* | Optional comma-separated user allowlist (empty = public bot) |
| `FORCE_SUB_CHANNEL` | *Empty / `@YourChannel`* | Channel username or `-100...` ID required before bot access (`none` disables) |
| `FORCE_SUB_LABEL` | `Community` | Public display label shown on the force-join button and prompt |
| `TELEGRAM_API_ID` / `TELEGRAM_API_HASH` | *Empty* | Credentials from [my.telegram.org](https://my.telegram.org) (required for Local Bot API 2 GB mode) |
| `LOCAL_BOT_API_URL` | *Empty* | Self-hosted `telegram-bot-api` URL (e.g. `http://localhost:8081`) for 2,000 MB uploads |
| `LOCAL_BOT_API_LOCAL_MODE` | `true` (`false` in `.env.example`) | Enable zero-copy local file path delivery when sharing storage with Local Bot API |
| `AUTO_START_LOCAL_BOT_API` | `true` | Auto-start local `telegram-bot-api` daemon when binary and API credentials exist |
| `MAX_FILE_SIZE_MB` | `2000` / `50` | Active upload ceiling in MB (verified against Bot API server status) |
| `AUTO_SPLIT_OVERSIZED_VIDEOS` | `true` | Automatically split oversized videos, audio files, and archives |
| `ENABLE_VIDEO_COMPRESSION` | `false` | Optional lossy re-encode instead of lossless segment splitting |
| `MAX_CONCURRENT_DOWNLOADS` | `5` | Parallel download semaphore slots per process |
| `COOKIES_CONTENT` | *Empty* | Netscape or Base64 `cookies.txt` (can also be uploaded in chat via `/cookies`) |
| `INSTAGRAM_COOKIES` / `INSTAGRAM_SESSION_ID` | *Empty* | Optional Instagram cookie string or `sessionid` |
| `TERABOX_COOKIE` / `NDUS` | *Empty* | Optional TeraBox `ndus` cookie for direct `dlink` resolution |
| `DISKWALA_API_URL` / `DISKWALA_API_KEY` | *Empty* | Custom DiskWala resolver proxy URL (`POST` JSON + `x-api-key` / `Bearer`) |
| `COBALT_API_URL` / `COBALT_API_KEY` | *Empty* | Custom Cobalt API endpoint & key (`Api-Key` header) |
| `PIPED_API_URL` / `INVIDIOUS_API_URL` | *Empty* | Custom Piped / Invidious relay URLs for YouTube fallback |
| `YOUTUBE_PROXY` / `PROXY_URL` | *Empty* | HTTP/SOCKS5 proxy URL for YouTube `yt-dlp` and token requests |
| `PROMO_CHANNELS_ENABLED` | `true` (`false` to disable) | Attach `MOD_APK_CHANNEL` & `WALLPAPER_CHANNEL` buttons under delivered media |
| `BUYMEACOFFEE_URL` | *Empty / Optional* | Optional donation link button shown in `/start` & `/admin` (hidden when empty) |

---

## 🤖 Commands

### Public User Commands

| Command | Aliases | Description |
|---|---|---|
| `/start` | — | Interactive welcome hub & quick shortcuts |
| `/dl [res] <url>` | `/download`, `/get` | Download media link (supports `360`/`480`/`720`/`1080`, groups, and link replies) |
| `/mp3 <url>` | `/audio` | Extract 192 kbps MP3 audio with cover art & ID3 tags |
| `/pfp <user\|url>` | `/profile`, `/avatar` | Download HD profile picture / avatar across 9 supported platforms |
| `/stop` | `/cancel` | Abort active downloads and clear session state |
| `/ping` | — | Check bot response latency |
| `/help` | — | Interactive user manual and usage examples |
| `/admin` | `/contact` | Developer contact & bug reporting |

### Administrator Commands (`ADMIN_ID` only)

| Command | Aliases | Description |
|---|---|---|
| `/stats` | `/analytics` | Bot analytics dashboard, user totals, and platform breakdown |
| `/server` | `/api` | Active Telegram Bot API ceiling (`50 MB` vs `2000 MB`) and server mode |
| `/about` | — | Internal engine stack, concurrency, uptime, and release version |
| `/changelog` | — | Latest release notes & broadcast template |
| `/cookies` | `/cookie` | Cookie status inspection, paste upload, or `clear` |
| `/clean` | `/clearcache` | Purge leftover temp directories in `downloads/` |
| `/broadcast <msg>` | — | Send an announcement to all registered bot users |

<details>
<summary>Optional: Pasteable @BotFather <code>/setcommands</code> list for your fork</summary>

```text
start - Start the bot & main menu
dl - Download link (optional quality: /dl 720 url)
mp3 - Extract MP3 audio (192kbps)
pfp - Download HD profile picture / avatar
stop - Stop active downloads & clear sessions
ping - Check bot response latency
help - User manual & instructions
admin - Contact developer / report a bug
```

</details>

---

## 🚀 Production Deployment

### Option 1: Docker Compose (Recommended — 2 GB Upload Mode)

Runs both the bot (`Dockerfile`, `python:3.12-slim`) and a self-hosted `aiogram/telegram-bot-api` container sharing a local volume:

```bash
cp .env.example .env
# Fill TELEGRAM_BOT_TOKEN, TELEGRAM_API_ID, TELEGRAM_API_HASH, ADMIN_ID
docker compose up -d
docker compose logs -f
```

### Option 2: Render / Cloud Web Service

Use the included [`render.yaml`](render.yaml) blueprint or connect your fork directly as a Web Service (`Dockerfile` bundles Python `3.12-slim`, `FFmpeg`, `yt-dlp[default]`, `deno`, `curl_cffi`, and `pytubefix`):

* `bot.py` binds an HTTP health endpoint to `$PORT` automatically.
* Set `TELEGRAM_BOT_TOKEN`, `ADMIN_ID`, and your own `FORCE_SUB_CHANNEL` (or `none`) in the service dashboard.

### Option 3: Linux `systemd` Service

```ini
[Unit]
Description=Universal Media Downloader Telegram Bot
After=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/universal-media-downloader-bot
ExecStart=/home/ubuntu/universal-media-downloader-bot/venv/bin/python bot.py
Restart=always
RestartSec=5
EnvironmentFile=/home/ubuntu/universal-media-downloader-bot/.env

[Install]
WantedBy=multi-user.target
```

---

## 🧪 Testing

CI runs [`test_downloader.py`](test_downloader.py) across Python `3.11` and `3.12` (see [`.github/workflows/ci.yml`](.github/workflows/ci.yml)):

```bash
python3 -m unittest test_downloader.py -v
```

```text
Ran 53 tests in 34.404s

OK
```

---

## 📂 Project Structure

```text
universal-media-downloader-bot/
├── .github/workflows/ci.yml  # GitHub Actions CI matrix (Python 3.11 & 3.12)
├── scripts/
│   └── start_local_bot_api.sh # Standalone Local Bot API server launcher
├── analytics.py              # SQLite WAL telemetry & user persistence (data/bot.db)
├── bot.py                    # Async Telegram handlers, progress UI, & batch delivery
├── config.py                 # Environment, proxy, cookie, & Bot API limit configuration
├── downloader.py             # Multi-engine extractors, BotGuard POT, & FFmpeg splitters
├── local_api_manager.py      # Managed local telegram-bot-api daemon controller
├── test_downloader.py        # 53-test automated verification suite
├── requirements.txt          # Python & JS runtime dependency manifest
├── Dockerfile                # Production Python 3.12 + FFmpeg container image
├── docker-compose.yml        # Full Bot + Local Bot API (2 GB) Compose stack
├── render.yaml               # Render Web Service deployment blueprint
├── .env.example              # Documented environment variable template
├── CHANGELOG.md              # Release changelog
└── README.md                 # Project documentation
```

---

## 📄 License

Distributed under the **MIT License**. See [`LICENSE`](LICENSE) for full terms.

<p align="center"><img src=".github/assets/footer.svg" width="100%" alt="Made by Rahil Anwar" /></p>

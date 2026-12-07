<div align="center">

# ⚡ Universal Media Downloader Bot

**An advanced, multi-engine Telegram bot for downloading videos, audio, carousels, documents, and HD avatars in full original quality from 1,000+ platforms — with cookie-less YouTube datacenter IP bypass and automatic multi-part splitting.**

[![Release](https://img.shields.io/badge/Release-v2.10.0-blue.svg?style=for-the-badge)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/Tests-50%20Passed-brightgreen.svg?style=for-the-badge)](test_downloader.py)
[![Telegram Bot API](https://img.shields.io/badge/Telegram_Bot_API-21.0%2B-2CA5E0.svg?style=for-the-badge&logo=telegram&logoColor=white)](https://github.com/python-telegram-bot/python-telegram-bot)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED.svg?style=for-the-badge&logo=docker&logoColor=white)](docker-compose.yml)
[![License](https://img.shields.io/badge/License-MIT-green.svg?style=for-the-badge)](LICENSE)

<p align="center">
  <a href="#-key-capabilities">Capabilities</a> •
  <a href="#-youtube-datacenter-bypass-stack">YouTube Bypass</a> •
  <a href="#-supported-platforms">Platforms</a> •
  <a href="#-system-architecture">Architecture</a> •
  <a href="#-quick-start">Quick Start</a> •
  <a href="#-configuration-reference">Configuration</a> •
  <a href="#-commands">Commands</a> •
  <a href="#-production-deployment">Deployment</a>
</p>

</div>

---

## 🌟 Overview

**Universal Media Downloader** is engineered for reliability under real-world hosting constraints. Unlike single-wrapper bots that break when YouTube throttles cloud IPs or fail on 50+ MB Telegram upload limits, it combines **specialized platform APIs**, an **in-process Node 24 BotGuard PO-token solver**, **federated proxy relays (Piped, Invidious, Cobalt)**, and **lossless FFmpeg/binary chunk splitting**.

* **Zero artificial media ceilings:** Oversized videos, MP3 tracks, archives/documents, and up to 50-item carousels are automatically split or batched rather than rejected.
* **Resilient on cloud & shared hosts:** Works out of the box on Render, Railway, Koyeb, Docker, and VPS servers with dynamic `$PORT` health checks and non-blocking async workers.
* **Live interactive UX:** Streamed progress bars (speed + ETA), inline resolution & format pickers (`Full HD File`, `Extract MP3 Audio`), and instant `/stop` task cancellation.

---

## ✨ Key Capabilities

| Capability | Technical Implementation |
|---|---|
| 🛡️ **5-Engine Cookie-Less YouTube Stack** | `yt-dlp` (+ `EmbeddedBotGuardPTP` & Deno/Node EJS) → `pytubefix` → `Cobalt` → `Piped` Federated Proxy → `Invidious local=true` Proxy |
| 🚀 **Up to 2,000 MB (2 GB) Uploads** | Auto-detects or manages self-hosted `telegram-bot-api` (`LOCAL_BOT_API_URL` + zero-copy local mode) |
| ✂️ **Universal Size-Limit Removal** | Auto-splits oversized **videos** (`-c copy` keyframes), **audio** (MP3/M4A segments), **documents/archives** (chunked `.part001+`), and **50-item albums** (10-item Telegram batches) |
| 📸 **Deep Instagram & Social Recovery** | SaveInsta JWT decoding + Cobalt fallback + `Instaloader` + `gallery-dl` for Reels, Stories, single posts, and carousels |
| 🐦 **Resilient X (Twitter) Extraction** | Expands `t.co` links; cascades through `fxTwitter`, `vxTwitter`, Twitter Syndication `mediaDetails`, and `yt-dlp` (with video-to-MP3 support) |
| 👤 **HD Profile & Avatar Downloader** | Resolves full-resolution profile pictures across Instagram, TikTok, X, GitHub, Telegram, YouTube, Reddit, and Threads via `/pfp`, link, or `@username` |
| 📊 **SQLite WAL Telemetry** | Non-blocking concurrent download counters, per-platform breakdowns, daily/weekly activity metrics, and user registry at `data/bot.db` |
| ⚡ **Smart Cache & Hygiene** | Automatic startup purge of stale temp folders (`>2h`), background cleanup after delivery, and `/clean` admin command |

---

## 🔓 YouTube Datacenter Bypass Stack

Cloud hosts (Render, AWS, GCP) commonly receive *"Sign in to confirm you're not a bot"* from YouTube's Innertube edge. This bot defeats that automatically without requiring cookies:

```mermaid
flowchart LR
    U["📺 YouTube / Shorts / Music URL"] --> N["URL Normalizer + Video ID Extractor"]
    N --> E1["1️⃣ yt-dlp + EmbeddedBotGuardPTP + Deno/Node EJS"]
    E1 -->|"Blocked / Failed"| E2["2️⃣ pytubefix (VISION_OS, ANDROID_VR, Web BotGuard PO Token)"]
    E2 -->|"IP Blocked"| E3["3️⃣ Cobalt External Relay Pool"]
    E3 -->|"Unavailable / Login Req"| E4["4️⃣ Piped Federated Proxy (chunked Range + Origin/Referer)"]
    E4 -->|"Unavailable"| E5["5️⃣ Invidious local=true Proxy (api.invidious.io dynamic nodes)"]
    E1 & E2 & E3 & E4 & E5 --> OUT["✅ Native MP4 Mux (+faststart) or 192k MP3"]
```

1. **In-Process BotGuard PO-Token Provider (`EmbeddedBotGuardPTP`):** Registered inside `yt-dlp`'s native POT plugin pipeline using `pytubefix`'s Node 24 BotGuard VM — supplies `GVS`, `PLAYER`, and `SUBS` tokens automatically with no external sidecar server.
2. **Federated Proxy Relays (`Piped` + `Invidious local=true` + `Cobalt`):** When YouTube blacklists the host's IP range altogether, media streams are extracted and fetched through federated relay nodes with automatic `Origin`/`Referer` headers and chunked HTTP `Range` recovery.
3. **Optional Network Overrides:** Supply `YOUTUBE_PROXY`, `PIPED_API_URL`, `INVIDIOUS_API_URL`, or `COBALT_API_URL` (+ `COBALT_API_KEY`) in `.env` at any time without code edits.

---

## 🌐 Supported Platforms

| Platform | Content Types | Extraction Stack | Highlights |
|---|---|---|---|
| **YouTube & YT Music** | Videos, Shorts, Live VODs, Audio | `yt-dlp` + BotGuard POT, `pytubefix`, `Cobalt`, `Piped`, `Invidious` | Native up to 4K/60fps MP4 (`+faststart`), 192k MP3 with artwork |
| **Instagram** | Reels, Posts, Carousels, Stories | SaveInsta + Cobalt + `Instaloader` + `gallery-dl` + `yt-dlp` | Up to 50 carousel slides in 10-item Telegram batches; MP3 from Reels |
| **X (Twitter)** | Videos, GIFs, Photos, `t.co` links | `fxTwitter` + `vxTwitter` + Syndication API + `yt-dlp` | Bitrate-aware variant picking, original-res photos, video-to-MP3 |
| **TikTok** | Videos, Slideshows, Audio | Direct TikTok resolvers + `yt-dlp` | Clean watermark-free streams & dedicated audio extraction |
| **Reddit** | Videos (`v.redd.it`), Galleries, Audio | Native Reddit JSON API + FFmpeg DASH sync | Automatic `v.redd.it` video/audio muxing & smart link resolution |
| **Threads** | Posts, Videos, Photos, Profiles | `yt-dlp` (`curl_cffi` Chrome impersonation) + `gallery-dl` | Supports both `threads.net` and `threads.com` |
| **GitHub** | Repositories, Releases, Gists, Files | GitHub REST API + Archive streamer | Repo archives, release assets, auto-split oversized ZIPs |
| **TeraBox & DiskWala** | Shared files & video streams | Direct Gateway / Custom Resolver API | `ndus` cookie support for TeraBox; chunk-safe large file delivery |
| **Pinterest** | Video Pins, Image Pins, Idea Pins | `pinterest-downloader` + `yt-dlp` + `gallery-dl` | Shortlink (`pin.it`) resolution & HD stream selection |
| **Web Articles & Images** | News pages, direct `.jpg/.png/.webp` | OpenGraph / BeautifulSoup + Pillow sanitizer | Extracts clean article text/hero media and sanitizes direct images |
| **1,000+ Others** | Facebook, Vimeo, Twitch, SoundCloud, etc. | `yt-dlp` + `gallery-dl` fallback | Universal extractor pipeline |

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    IN["📩 Incoming Telegram Update"] --> GUARD{"Auth, Force-Sub & Semaphore (5 slots)"}
    GUARD --> ROUTE{"URL Classifier & Normalizer"}

    ROUTE -->|"Profile / @handle"| PFP["👤 HD Avatar Resolver"]
    ROUTE -->|"GitHub / TeraBox / DiskWala"| CLOUD["☁️ Direct Cloud & Repo Gateways"]
    ROUTE -->|"Instagram / X / TikTok / Reddit / Threads"| SOC["🌐 Specialized Multi-Tier Social Extractors"]
    ROUTE -->|"YouTube / 1,000+ Sites"| YT["⚡ 5-Engine YouTube / yt-dlp Core"]
    ROUTE -->|"News / Editorial"| ART["📰 OpenGraph Article Extractor"]

    PFP & CLOUD & SOC & YT & ART --> PKG{"Size > Active Server Limit?"}
    PKG -->|"Video"| VSPLIT["✂️ FFmpeg Keyframe Segmenter"]
    PKG -->|"Audio"| ASPLIT["🎵 FFmpeg Audio Segmenter"]
    PKG -->|"Document / Archive"| DSPLIT["📦 Binary Chunk Splitter (.part001+)"]
    PKG -->|"Album (<=50 items)"| BATCH["🖼️ 10-Item MediaGroup Batcher + Doc Fallback"]
    PKG -->|"Within Limit"| SEND["📤 Telegram Delivery Engine"]

    VSPLIT & ASPLIT & DSPLIT & BATCH --> SEND
    SEND --> UI["✨ Delivered + Interactive Action Buttons"]
```

---

## ⚡ Quick Start

### Prerequisites

* **Python 3.11+** (tested on Python 3.11 & 3.12; `deno` & `nodejs-wheel-binaries` install via `requirements.txt`)
* **FFmpeg** on system `PATH` (`sudo apt install ffmpeg` on Debian/Ubuntu) — `imageio-ffmpeg` is also bundled as fallback
* A Telegram Bot Token from [@BotFather](https://t.me/BotFather)

### 1. Clone & Install

```bash
git clone https://github.com/rahilanw4r/universal-media-downloader-bot.git
cd universal-media-downloader-bot

python3 -m venv venv
source venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt
```

### 2. Configure Environment

```bash
cp .env.example .env
nano .env
```

Minimal `.env`:

```env
TELEGRAM_BOT_TOKEN=123456789:ABCDefGhIJKlmNoPQRsTUVwxyZ
```

### 3. Run Locally

```bash
python3 bot.py
```

---

## ⚙️ Configuration Reference

All settings are configured via environment variables or `.env`:

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | *Required* | Bot token from [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_API_ID` | *Empty* | App API ID from [my.telegram.org](https://my.telegram.org) (for Local Bot API / 2 GB uploads) |
| `TELEGRAM_API_HASH` | *Empty* | App API Hash from [my.telegram.org](https://my.telegram.org) |
| `LOCAL_BOT_API_URL` | *Empty* | Self-hosted `telegram-bot-api` URL (e.g. `http://localhost:8081`) to unlock 2,000 MB uploads |
| `LOCAL_BOT_API_LOCAL_MODE` | `true` (`config.py`) / `false` (`.env.example`) | Zero-copy file path delivery when bot and Bot API server share volumes |
| `AUTO_START_LOCAL_BOT_API` | `true` | Auto-launch local `telegram-bot-api` daemon when binary and API credentials exist |
| `MAX_FILE_SIZE_MB` | `2000` / `50` | Active upload ceiling in MB (dynamically verified against Local Bot API status) |
| `AUTO_SPLIT_OVERSIZED_VIDEOS` | `true` | Auto-split oversized videos, audio tracks, and documents into sequential parts |
| `ENABLE_VIDEO_COMPRESSION` | `false` | Optional lossy re-encode instead of lossless splitting |
| `MAX_CONCURRENT_DOWNLOADS` | `5` | Parallel download semaphore limit per bot process |
| `FORCE_SUB_CHANNEL` | `@Bootscreen` | Required channel username before use (leave empty or `none` to disable) |
| `ALLOWED_TELEGRAM_USER_IDS` | *Empty* | Comma-separated allowlist of Telegram user IDs (empty = public bot) |
| `ADMIN_ID` | *Empty* | Comma-separated admin user IDs for `/stats`, `/cookies`, `/clean`, `/broadcast` |
| `COOKIES_CONTENT` | *Empty* | Netscape format or Base64 cookies string (or upload in chat via `/cookies`) |
| `INSTAGRAM_COOKIES` / `INSTAGRAM_SESSION_ID` | *Empty* | Dedicated Instagram cookie string or `sessionid` value |
| `TERABOX_COOKIE` | *Empty* | TeraBox `ndus` cookie for authenticated high-speed resolution |
| `DISKWALA_API_KEY` / `DISKWALA_API_URL` | *Empty* | Optional custom DiskWala resolver API credentials |
| `COBALT_API_URL` / `COBALT_API_KEY` | *Empty* | Custom Cobalt API endpoint & key (`Api-Key` header) |
| `PIPED_API_URL` | *Empty* | Custom Piped backend URL (takes priority over public Piped nodes) |
| `INVIDIOUS_API_URL` | *Empty* | Custom Invidious URL (`local=true` proxying) |
| `YOUTUBE_PROXY` / `PROXY_URL` | *Empty* | Optional HTTP/SOCKS5 proxy URL for YouTube `yt-dlp`, `pytubefix`, and token requests |
| `PROMO_CHANNELS_ENABLED` | `true` | Attach curated **Mod APK** & **4K Wallpaper** channel buttons/footers to menus & media |
| `MOD_APK_CHANNEL` | `ModRepository` | Mod APKs channel handle promoted via inline buttons |
| `WALLPAPER_CHANNEL` | `WallpapersRepository` | 4K Wallpapers channel handle promoted via inline buttons |
| `COMMUNITY_CHANNEL` | `BootScreenCommunity` | Community discussion channel handle showcased in `/channels` |

---

## 🤖 Commands

### User Commands

| Command | Aliases | Description |
|---|---|---|
| `/start` | — | Interactive welcome hub, feature shortcuts, and bot status |
| `/help` | — | Complete supported-platforms guide and usage examples |
| `/mp3 <url>` | `/audio` | Extract 192 kbps MP3 with embedded thumbnail & ID3 tags |
| `/pfp <url or user>` | `/profile`, `/avatar` | Fetch full-resolution profile picture from 8+ platforms |
| `/channels` | `/explore` | Browse Official Mod APK, 4K Wallpaper, Updates & Community channels |
| `/stop` | `/cancel` | Abort active downloads and reset session state |
| `/ping` | — | Measure bot response latency and live upload server status |
| `/server` | `/api` | Inspect active Telegram API ceiling (`50 MB` vs `2000 MB`), disk, and engine status |
| `/stats` | `/analytics` | Personal download summary (full global breakdown for admins) |
| `/about` | — | Bot engine architecture and release version (`v2.10.0`) |
| `/changelog` | — | Latest release notes directly in Telegram |
| `/admin` | `/contact` | Direct developer contact (`@RahilAnw4r`) |

### Administrator Commands

| Command | Aliases | Description |
|---|---|---|
| `/stats` | `/analytics` | Global user count, total downloads, platform breakdown, and active slots |
| `/cookies` | `/cookie` | Inspect active YouTube/Instagram/TeraBox cookies or upload fresh `cookies.txt` |
| `/clean` | `/clearcache` | Purge cached temp directories in `downloads/` |
| `/broadcast <msg>` | — | Send an announcement to all registered bot users |

---

## 🚀 Production Deployment

### Option 1: Docker Compose (Recommended — 2 GB Upload Mode)

Runs both the bot (`Dockerfile`, `python:3.12-slim`) and a self-hosted `aiogram/telegram-bot-api` container sharing a local volume:

```bash
cp .env.example .env
# Fill TELEGRAM_BOT_TOKEN, TELEGRAM_API_ID, TELEGRAM_API_HASH
docker compose up -d
docker compose logs -f
```

### Option 2: Render / Cloud Web Service

Use the included [`render.yaml`](render.yaml) blueprint or connect the repository directly as a Web Service (`Dockerfile` builds Python `3.12-slim` + `FFmpeg` + `yt-dlp[default]` + `deno` + `pytubefix`):

* `bot.py` binds an HTTP health endpoint to `$PORT` automatically so Render/Koyeb health checks stay green.
* Set `TELEGRAM_BOT_TOKEN` in your service environment dashboard (and optionally `YOUTUBE_PROXY` or `COOKIES_CONTENT`).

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
Ran 50 tests in 15.068s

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
├── test_downloader.py        # 50-test automated verification suite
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

---

<div align="center">

**Built with ❤️ by [Rahil Anwar](https://github.com/rahilanw4r)**

Community & Updates: **[@BootScreenCommunity](https://t.me/BootScreenCommunity)** • Support: **[@RahilAnw4r](https://t.me/RahilAnw4r)**

</div>

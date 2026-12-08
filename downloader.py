import asyncio
import base64
import time
import os
import re
import sys
import html
import json
import secrets
import shutil
import tempfile
import logging
import subprocess
import http.cookiejar
import math
import random
import uuid
import urllib.parse
from urllib.parse import quote, unquote, urlparse, urljoin, parse_qs, urlencode, urlunparse
from pathlib import Path
from typing import Optional, Dict, Any, List, Callable, Tuple
from concurrent.futures import ThreadPoolExecutor

STREAM_CHUNK_SIZE = 524288  # 512 KB streaming buffer for high-throughput downloads

try:
    from PIL import Image, ImageFilter
except ImportError:
    Image = None
    ImageFilter = None

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

try:
    import imageio_ffmpeg
    FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG_EXE = shutil.which("ffmpeg") or "ffmpeg"

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

try:
    import requests
except ImportError:
    requests = None

try:
    import instaloader
except ImportError:
    instaloader = None

try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

import config

try:
    from pinterest_downloader import Pinterest
except ImportError:
    Pinterest = None

try:
    from pytubefix import YouTube as PytubeYouTube
except ImportError:
    PytubeYouTube = None

logger = logging.getLogger(__name__)

_POT_PROVIDER_REGISTERED = False


def _register_embedded_botguard_pot_provider() -> bool:
    """
    Register an in-process yt-dlp PoTokenProvider backed by pytubefix's local Node BotGuard VM.
    Generates GVS/Player/Subs PO tokens automatically without an external bgutil server or cookies.
    """
    global _POT_PROVIDER_REGISTERED
    if _POT_PROVIDER_REGISTERED:
        return True
    try:
        from yt_dlp.extractor.youtube.pot import provider as pot_prov, utils as pot_utils
        from pytubefix.botGuard import bot_guard

        @pot_prov.register_provider
        class EmbeddedBotGuardPTP(pot_prov.PoTokenProvider):
            PROVIDER_NAME = "embedded_botguard"
            PROVIDER_VERSION = "1.0.0"
            _SUPPORTED_CLIENTS = None
            _SUPPORTED_CONTEXTS = (
                pot_prov.PoTokenContext.GVS,
                pot_prov.PoTokenContext.PLAYER,
                pot_prov.PoTokenContext.SUBS,
            )
            _SUPPORTED_EXTERNAL_REQUEST_FEATURES = None

            def is_available(self) -> bool:
                return True

            def _real_request_pot(self, request: pot_prov.PoTokenRequest) -> pot_prov.PoTokenResponse:
                binding, _ = pot_utils.get_webpo_content_binding(request)
                if not binding:
                    binding = request.visitor_data or request.video_id
                if not binding:
                    raise pot_prov.PoTokenProviderRejectedRequest("No PO-token binding available")
                token = bot_guard.generate_po_token(binding)
                if not token:
                    raise pot_prov.PoTokenProviderError("Empty PO token from BotGuard VM")
                return pot_prov.PoTokenResponse(po_token=token)

        @pot_prov.register_preference(EmbeddedBotGuardPTP)
        def _embedded_botguard_pref(provider, request):
            return 1000

        _POT_PROVIDER_REGISTERED = True
        return True
    except Exception as e:
        logger.debug("Embedded BotGuard PoTokenProvider unavailable: %s", e)
        return False


_register_embedded_botguard_pot_provider()

# Regex pattern to identify URLs in text
URL_REGEX = re.compile(
    r"(https?://(?:www\.|(?!www))[a-zA-Z0-9][a-zA-Z0-9-]+[a-zA-Z0-9]\.[^\s]{2,}|www\.[a-zA-Z0-9][a-zA-Z0-9-]+[a-zA-Z0-9]\.[^\s]{2,}|https?://[^\s]+)"
)

# Supported platform domains for friendly UI labeling
PLATFORM_DOMAINS = {
    "instagram.com": "Instagram",
    "instagr.am": "Instagram",
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "twitter.com": "X (Twitter)",
    "x.com": "X (Twitter)",
    "t.co": "X (Twitter)",
    "tiktok.com": "TikTok",
    "pinterest.com": "Pinterest",
    "pin.it": "Pinterest",
    "reddit.com": "Reddit",
    "redd.it": "Reddit",
    "facebook.com": "Facebook",
    "fb.watch": "Facebook",
    "fb.com": "Facebook",
    "threads.net": "Threads",
    "threads.com": "Threads",
    "diskwala.com": "DiskWala",
    "diskwala.fun": "DiskWala",
    "terabox.com": "TeraBox",
    "teraboxapp.com": "TeraBox",
    "terabox.app": "TeraBox",
    "1024tera.com": "TeraBox",
    "1024terabox.com": "TeraBox",
    "terasharelink.com": "TeraBox",
    "terasharefile.com": "TeraBox",
    "terafileshare.com": "TeraBox",
    "teraboxshare.com": "TeraBox",
    "teraboxlink.com": "TeraBox",
    "freeterabox.com": "TeraBox",
    "4funbox.com": "TeraBox",
    "mirrobox.com": "TeraBox",
    "nephobox.com": "TeraBox",
    "momerybox.com": "TeraBox",
    "tibibox.com": "TeraBox",
}

DISKWALA_DOMAINS = (
    "diskwala.com",
    "diskwala.fun",
)

TWITTER_DOMAINS = (
    "twitter.com",
    "x.com",
    "t.co",
)

TERABOX_DOMAINS = (
    "terabox.com",
    "teraboxapp.com",
    "terabox.app",
    "1024tera.com",
    "1024terabox.com",
    "terasharelink.com",
    "terasharefile.com",
    "terafileshare.com",
    "teraboxshare.com",
    "teraboxlink.com",
    "freeterabox.com",
    "4funbox.com",
    "mirrobox.com",
    "nephobox.com",
    "momerybox.com",
    "tibibox.com",
)

TIKTOK_DOMAINS = (
    "tiktok.com",
    "tiktokv.com",
    "douyin.com",
)

YOUTUBE_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
)

REDDIT_DOMAINS = (
    "reddit.com",
    "redd.it",
    "v.redd.it",
    "i.redd.it",
    "preview.redd.it",
    "reddit.app.link",
    "redditmedia.com",
    "vxreddit.com",
    "rxddit.com",
)

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac", ".opus", ".wma"}
DOCUMENT_EXTS = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".pdf", ".apk", ".ipa", ".exe", ".dmg", ".doc", ".docx"}

NEWS_DOMAINS = {
    "bbc.com": "BBC News",
    "bbc.co.uk": "BBC News",
    "cnn.com": "CNN",
    "edition.cnn.com": "CNN",
    "nytimes.com": "The New York Times",
    "theguardian.com": "The Guardian",
    "reuters.com": "Reuters",
    "bloomberg.com": "Bloomberg",
    "forbes.com": "Forbes",
    "techcrunch.com": "TechCrunch",
    "theverge.com": "The Verge",
    "wired.com": "Wired",
    "arstechnica.com": "Ars Technica",
    "engadget.com": "Engadget",
    "medium.com": "Medium",
    "substack.com": "Substack",
    "wikipedia.org": "Wikipedia",
    "washingtonpost.com": "The Washington Post",
    "wsj.com": "The Wall Street Journal",
    "aljazeera.com": "Al Jazeera",
    "huffpost.com": "HuffPost",
    "vox.com": "Vox",
    "businessinsider.com": "Business Insider",
    "apnews.com": "Associated Press",
    "cnbc.com": "CNBC",
    "time.com": "Time",
    "nationalgeographic.com": "National Geographic",
    "theatlantic.com": "The Atlantic",
    "economist.com": "The Economist",
    "indiatimes.com": "Times of India",
    "hindustantimes.com": "Hindustan Times",
    "ndtv.com": "NDTV",
    "dawn.com": "DAWN",
}

IMAGE_HOST_DOMAINS = {
    "imgur.com": "Imgur",
    "i.imgur.com": "Imgur",
    "unsplash.com": "Unsplash",
    "images.unsplash.com": "Unsplash",
    "pexels.com": "Pexels",
    "flickr.com": "Flickr",
    "postimg.cc": "PostImage",
    "ibb.co": "ImgBB",
    "i.ibb.co": "ImgBB",
}


def find_urls(text: str) -> List[str]:
    """Extract all URLs from a given message text, including scheme-less domain links."""
    if not text:
        return []
    urls = URL_REGEX.findall(text)
    if not urls:
        # Check for naked domain-based URLs (e.g. instagram.com/..., t.me/..., etc.)
        naked_regex = re.compile(
            r"(?:^|\s)((?:[a-zA-Z0-9-]+\.)+(?:com|net|org|me|be|cc|tv|co|io|in|app)/[^\s]+)",
            re.IGNORECASE,
        )
        for m in naked_regex.finditer(text):
            candidate = m.group(1).strip()
            urls.append("https://" + candidate)
    return urls


def _get_url_host(url: str) -> str:
    """Safely extract lowercase hostname from URL without port."""
    if not url:
        return ""
    try:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        host = urlparse(url).netloc.lower()
        if ":" in host:
            host = host.split(":")[0]
        return host
    except Exception:
        return ""


INSTAGRAM_RESERVED = {
    "p", "reel", "reels", "tv", "stories", "explore", "accounts", "direct",
    "api", "about", "legal", "developer", "static", "directory", "settings",
    "emails", "download", "graphql", "channel",
}

TWITTER_RESERVED = {
    "status", "statuses", "i", "home", "explore", "notifications", "messages",
    "search", "hashtag", "intent", "settings", "tos", "privacy", "about",
    "login", "signup", "help", "download", "rules",
}

GITHUB_RESERVED = {
    "features", "topics", "collections", "trending", "events", "marketplace",
    "pricing", "settings", "notifications", "search", "about", "contact",
    "security", "login", "join", "pulls", "issues", "orgs", "stars",
    "sponsors", "explore", "site", "customer-stories", "enterprise", "git-guides",
}

TELEGRAM_RESERVED = {
    "joinchat", "c", "share", "addstickers", "addtheme", "s", "iv",
    "proxy", "socks", "contact", "setlanguage", "login",
}

PINTEREST_RESERVED = {
    "pin", "ideas", "search", "today", "settings", "business", "about",
    "newsroom", "careers", "press",
}


def _format_canonical_profile_tuple(platform: str, username: str) -> Tuple[str, str, str]:
    """Helper to return standardized tuple (platform, username, canonical_url) for profile."""
    if platform == "Instagram":
        return ("Instagram", username, f"https://www.instagram.com/{username}/")
    elif platform == "GitHub":
        return ("GitHub", username, f"https://github.com/{username}")
    elif platform == "Telegram":
        return ("Telegram", username, f"https://t.me/{username}")
    elif platform == "X (Twitter)":
        return ("X (Twitter)", username, f"https://x.com/{username}")
    elif platform == "YouTube":
        return ("YouTube", username, f"https://www.youtube.com/@{username}")
    elif platform == "TikTok":
        return ("TikTok", username, f"https://www.tiktok.com/@{username}")
    elif platform == "Reddit":
        return ("Reddit", username, f"https://www.reddit.com/user/{username}")
    elif platform == "Pinterest":
        return ("Pinterest", username, f"https://www.pinterest.com/{username}/")
    elif platform == "Threads":
        return ("Threads", username, f"https://www.threads.net/@{username}")
    return (platform, username, "")


def parse_profile_input(text: str) -> Optional[Tuple[str, str, str]]:
    """
    Parse a profile URL, platform:username identifier, naked domain link, or @handle into:
    (Platform, Username, CanonicalProfileURL).
    Supports Instagram, TikTok, X (Twitter), GitHub, Telegram, YouTube, Reddit, Pinterest, and Threads.
    """
    if not text:
        return None
    raw = text.strip()

    # Check for naked domain links like t.me/durov or instagram.com/cristiano
    known_domains = (
        "instagram.com", "instagr.am", "tiktok.com", "twitter.com",
        "x.com", "github.com", "t.me", "telegram.me", "youtube.com",
        "youtu.be", "reddit.com", "pinterest.com", "threads.net", "threads.com"
    )
    first_segment = raw.split("/")[0].lower()
    is_domain_url = any(first_segment == d or first_segment.endswith("." + d) for d in known_domains)

    # 1. URL pattern parsing
    if raw.startswith(("http://", "https://", "www.")) or "://" in raw or is_domain_url:
        u = raw if "://" in raw else "https://" + raw
        try:
            parsed = urlparse(u)
            host = parsed.netloc.lower()
            if host.startswith("www."):
                host = host[4:]
            path = parsed.path.strip("/")
            parts = [p for p in path.split("/") if p]

            # Instagram
            if host in ("instagram.com", "instagr.am"):
                if len(parts) == 1 and parts[0].lower() not in INSTAGRAM_RESERVED:
                    if re.match(r"^[a-zA-Z0-9._]{1,30}$", parts[0]):
                        return ("Instagram", parts[0], f"https://www.instagram.com/{parts[0]}/")

            # TikTok
            if any(host == d or host.endswith("." + d) for d in ("tiktok.com",)):
                m = re.search(r"/@([a-zA-Z0-9._]{2,24})", parsed.path)
                if m and not any(kw in parsed.path for kw in ("/video/", "/v/")):
                    return ("TikTok", m.group(1), f"https://www.tiktok.com/@{m.group(1)}")

            # Twitter / X
            if host in ("twitter.com", "x.com", "mobile.twitter.com"):
                if len(parts) == 1 and parts[0].lower() not in TWITTER_RESERVED:
                    if re.match(r"^[a-zA-Z0-9_]{1,15}$", parts[0]):
                        return ("X (Twitter)", parts[0], f"https://x.com/{parts[0]}")

            # GitHub
            if host == "github.com":
                if len(parts) == 1 and parts[0].lower() not in GITHUB_RESERVED:
                    if re.match(r"^[a-zA-Z0-9-]{1,39}$", parts[0]):
                        return ("GitHub", parts[0], f"https://github.com/{parts[0]}")

            # Telegram
            if host in ("t.me", "telegram.me"):
                if len(parts) == 1 and parts[0].lower() not in TELEGRAM_RESERVED:
                    if re.match(r"^[a-zA-Z0-9_]{5,32}$", parts[0]):
                        return ("Telegram", parts[0], f"https://t.me/{parts[0]}")

            # YouTube
            if any(host == d or host.endswith("." + d) for d in ("youtube.com", "youtu.be")):
                m = re.search(r"/(?:@|c/|channel/|user/)([a-zA-Z0-9._-]+)", parsed.path)
                if m and not any(kw in parsed.path for kw in ("/watch", "/shorts/", "/playlist")):
                    cand = m.group(1)
                    c_url = f"https://www.youtube.com/@{cand}" if not cand.startswith("UC") else f"https://www.youtube.com/channel/{cand}"
                    return ("YouTube", cand, c_url)

            # Pinterest
            if any(host == d or host.endswith("." + d) for d in ("pinterest.com",)):
                if len(parts) == 1 and parts[0].lower() not in PINTEREST_RESERVED:
                    if re.match(r"^[a-zA-Z0-9_-]{1,30}$", parts[0]):
                        return ("Pinterest", parts[0], f"https://www.pinterest.com/{parts[0]}/")

            # Reddit
            if any(host == d or host.endswith("." + d) for d in ("reddit.com",)):
                m = re.search(r"/(?:user|u)/([a-zA-Z0-9_-]{3,20})", parsed.path)
                if m and "/comments/" not in parsed.path:
                    return ("Reddit", m.group(1), f"https://www.reddit.com/user/{m.group(1)}")

            # Threads
            if host in ("threads.net", "threads.com"):
                m = re.search(r"/@([a-zA-Z0-9._]{1,30})", parsed.path)
                if m and "/post/" not in parsed.path:
                    return ("Threads", m.group(1), f"https://www.threads.net/@{m.group(1)}")
        except Exception:
            pass
        return None

    # 2. Key-value prefix or two words: platform:username or platform username
    prefix_map = {
        "instagram": "Instagram", "ig": "Instagram", "insta": "Instagram",
        "twitter": "X (Twitter)", "x": "X (Twitter)",
        "github": "GitHub", "gh": "GitHub",
        "telegram": "Telegram", "tg": "Telegram",
        "youtube": "YouTube", "yt": "YouTube",
        "tiktok": "TikTok", "tik": "TikTok",
        "reddit": "Reddit",
        "pinterest": "Pinterest", "pin": "Pinterest",
        "threads": "Threads",
    }

    # Pattern: "platform:username" or "platform/username"
    m_sep = re.match(r"^([a-zA-Z]+)[:/](@?[a-zA-Z0-9._-]+)$", raw)
    if m_sep:
        p_name = m_sep.group(1).lower()
        u_name = m_sep.group(2).lstrip("@")
        if p_name in prefix_map:
            plat = prefix_map[p_name]
            return _format_canonical_profile_tuple(plat, u_name)

    # Pattern: "platform username"
    words = raw.split()
    if len(words) == 2 and words[0].lower() in prefix_map:
        plat = prefix_map[words[0].lower()]
        u_name = words[1].lstrip("@")
        return _format_canonical_profile_tuple(plat, u_name)

    # Pattern: "@username" -> Default to Instagram
    if raw.startswith("@") and re.match(r"^@[a-zA-Z0-9._]{1,30}$", raw):
        return ("Instagram", raw[1:], f"https://www.instagram.com/{raw[1:]}/")

    # Pattern: single username like "cristiano" or "torvalds" -> default to Instagram
    if re.match(r"^[a-zA-Z0-9._]{2,30}$", raw) and raw.lower() not in prefix_map:
        return ("Instagram", raw, f"https://www.instagram.com/{raw}/")

    return None


def is_profile_url(url: str) -> bool:
    """Check if given URL corresponds to a user/channel profile page across supported platforms."""
    if not url:
        return False
    # Must have URL-like structure (scheme or domain with slash)
    if not (url.startswith(("http://", "https://", "www.")) or "://" in url or "/" in url):
        return False
    return parse_profile_input(url) is not None


def detect_platform(url: str) -> str:
    """Detect platform or brand name from URL using strict host-level matching."""
    if is_profile_url(url):
        p_info = parse_profile_input(url)
        if p_info:
            return p_info[0]

    host = _get_url_host(url)
    if not host:
        return "Web Video"

    # Specific multi-domain platform groups first (prevents substring conflicts like x.com in terabox.com)
    if any(host == d or host.endswith("." + d) for d in TERABOX_DOMAINS):
        return "TeraBox"
    if any(host == d or host.endswith("." + d) for d in DISKWALA_DOMAINS):
        return "DiskWala"
    if any(host == d or host.endswith("." + d) for d in TWITTER_DOMAINS):
        return "X (Twitter)"
    if any(host == d or host.endswith("." + d) for d in ("instagram.com", "instagr.am")):
        return "Instagram"
    if any(host == d or host.endswith("." + d) for d in ("youtube.com", "youtu.be")):
        return "YouTube"
    if any(host == d or host.endswith("." + d) for d in TIKTOK_DOMAINS):
        return "TikTok"
    if any(host == d or host.endswith("." + d) for d in ("pinterest.com", "pin.it")):
        return "Pinterest"
    if any(host == d or host.endswith("." + d) for d in REDDIT_DOMAINS):
        return "Reddit"
    if any(host == d or host.endswith("." + d) for d in ("facebook.com", "fb.watch", "fb.com")):
        return "Facebook"
    if any(host == d or host.endswith("." + d) for d in GITHUB_DOMAINS):
        return "GitHub"

    for domain, name in PLATFORM_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return name

    # News & Editorial outlets
    for domain, name in NEWS_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return name

    # Image hosting domains
    for domain, name in IMAGE_HOST_DOMAINS.items():
        if host == domain or host.endswith("." + domain):
            return name

    clean_u = url.split("?")[0].lower()
    ext = Path(clean_u).suffix.lower()
    if ext in VIDEO_EXTS:
        return "Web Video"
    if ext in IMAGE_EXTS:
        return "Image File"
    if ext in AUDIO_EXTS:
        return "Audio File"
    if ext in DOCUMENT_EXTS:
        return "Document File"

    # Fallback to cleanly formatted domain brand name
    parts = host.split(".")
    if len(parts) >= 2:
        sub = parts[-2]
        if sub in ("co", "com", "org", "net", "gov", "edu") and len(parts) >= 3:
            sub = parts[-3]
        return sub.capitalize()

    return "Web Video"


def detect_link_type(url: str) -> str:
    """
    Classify the given URL into a semantic category:
    'profile', 'image', 'video', 'audio', 'document', 'article', 'social', 'cloud', or 'webpage'.
    """
    if not url:
        return "webpage"

    # Profile & Avatar links
    if is_profile_url(url):
        return "profile"

    clean_url = url.split("?")[0].lower()
    host = _get_url_host(url)

    # 1. Direct file extensions
    ext = Path(clean_url).suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in DOCUMENT_EXTS:
        return "document"
    if ext in VIDEO_EXTS or ext in (".m3u8", ".mpd"):
        return "video"

    # 2. Known image hosting or direct photo platforms
    if any(host == d or host.endswith("." + d) for d in ("i.redd.it", "preview.redd.it", "i.imgur.com", "images.unsplash.com", "ibb.co", "i.ibb.co")):
        return "image"

    # 3. Dedicated video platforms
    if any(host == d or host.endswith("." + d) for d in ("youtube.com", "youtu.be", "v.redd.it", "vimeo.com", "dailymotion.com", "twitch.tv", "rumble.com", "bilibili.com")):
        return "video"
    if any(host == d or host.endswith("." + d) for d in TIKTOK_DOMAINS):
        return "video"
    if any(host == d or host.endswith("." + d) for d in ("instagram.com", "instagr.am")) and any(k in clean_url for k in ("/reel/", "/reels/", "/tv/")):
        return "video"
    if "fb.watch" in host or ("facebook.com" in host and "/videos/" in clean_url):
        return "video"
    if "/video/" in clean_url and any(host == d or host.endswith("." + d) for d in REDDIT_DOMAINS):
        return "video"

    # 4. Social media posts (video, image, or album)
    if any(host == d or host.endswith("." + d) for d in TWITTER_DOMAINS):
        return "social"
    if any(host == d or host.endswith("." + d) for d in ("instagram.com", "instagr.am")):
        return "social"
    if any(host == d or host.endswith("." + d) for d in REDDIT_DOMAINS):
        return "social"
    if any(host == d or host.endswith("." + d) for d in ("facebook.com", "fb.watch", "fb.com")):
        return "social"
    if any(host == d or host.endswith("." + d) for d in ("threads.net", "threads.com")):
        return "social"
    if is_pinterest_url(url):
        return "social"

    # 5. Cloud storage
    if any(host == d or host.endswith("." + d) for d in TERABOX_DOMAINS) or any(host == d or host.endswith("." + d) for d in DISKWALA_DOMAINS):
        return "cloud"

    # 6. Repositories and developer archives
    if any(host == d or host.endswith("." + d) for d in GITHUB_DOMAINS) or "gitlab.com" in host:
        return "document"

    # 7. Dedicated audio streaming
    if any(host == d or host.endswith("." + d) for d in ("soundcloud.com", "bandcamp.com", "mixcloud.com")):
        return "audio"

    # 8. Known news and editorial article domains
    if any(host == d or host.endswith("." + d) for d in NEWS_DOMAINS):
        return "article"

    # 9. Path-based article heuristics
    if any(marker in clean_url for marker in ("/news/", "/article/", "/articles/", "/story/", "/blog/", "/posts/", "/entry/")):
        return "article"

    return "webpage"


def is_pinterest_url(url: str) -> bool:
    """Check if URL belongs to Pinterest using host matching."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in ("pinterest.com", "pin.it"))


def resolve_pinterest_url(url: str) -> str:
    """Resolve shortened pin.it redirects to the canonical pinterest.com URL."""
    host = _get_url_host(url)
    if host == "pin.it" or host.endswith(".pin.it"):
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }
        try:
            r = requests.get(url, headers=headers, allow_redirects=True, timeout=10)
            if r.url and "pinterest.com" in r.url:
                return r.url
        except Exception:
            pass
    return url


def is_twitter_url(url: str) -> bool:
    """Check if URL belongs to X / Twitter using host matching."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in TWITTER_DOMAINS)


def is_instagram_url(url: str) -> bool:
    """Check if URL belongs to Instagram using host matching."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in ("instagram.com", "instagr.am"))


def extract_instagram_shortcode(url: str) -> Optional[str]:
    """Extract standard Instagram post/reel/tv shortcode from any URL format."""
    if not url:
        return None
    clean = re.sub(r"[?#].*$", "", url.strip()).rstrip("/")
    m = re.search(
        r"(?:instagram\.com|instagr\.am)/(?:(?:share/)?(?:[a-zA-Z0-9_.-]+/)?|)(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)",
        url,
    )
    if m:
        return m.group(1)
    parts = [p for p in clean.split("/") if p]
    for i, seg in enumerate(parts):
        if seg.lower() in ("p", "reel", "reels", "tv") and i + 1 < len(parts):
            cand = parts[i + 1]
            if re.match(r"^[A-Za-z0-9_-]+$", cand):
                return cand
    return None


def is_tiktok_url(url: str) -> bool:
    """Check if URL belongs to TikTok."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in TIKTOK_DOMAINS)


def is_youtube_url(url: str) -> bool:
    """Check if URL belongs to YouTube or YouTube Music."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in YOUTUBE_DOMAINS)


def normalize_youtube_url(url: str) -> str:
    """Strip noisy tracking parameters from YouTube URLs while preserving video/time identifiers."""
    if not url or not is_youtube_url(url):
        return url
    try:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        qs = parse_qs(parsed.query, keep_blank_values=False)

        # Preserve only meaningful playback parameters
        keep_keys = ("v", "t", "start", "end", "list", "index")
        cleaned_qs = {k: qs[k] for k in keep_keys if k in qs}

        # Convert youtu.be/<id> to canonical watch URL only if clean, or keep short URL clean
        new_query = urlencode(cleaned_qs, doseq=True)
        return urlunparse((parsed.scheme, host, parsed.path, "", new_query, ""))
    except Exception:
        return url


def extract_youtube_video_id(url: str) -> Optional[str]:
    """Extract the 11-character YouTube video ID from watch, shorts, live, embed, or youtu.be URLs."""
    if not url:
        return None
    try:
        candidate = url if url.startswith(("http://", "https://")) else "https://" + url
        parsed = urlparse(candidate)
        host = (parsed.netloc or "").lower().split(":")[0]
        if host.startswith("www."):
            host = host[4:]
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            vid = qs["v"][0].strip()
            if re.match(r"^[A-Za-z0-9_-]{11}$", vid):
                return vid
        parts = [p for p in parsed.path.split("/") if p]
        if host == "youtu.be" and parts:
            vid = parts[0].strip()
            if re.match(r"^[A-Za-z0-9_-]{11}$", vid):
                return vid
        if len(parts) >= 2 and parts[0].lower() in ("shorts", "live", "embed", "v"):
            vid = parts[1].strip()
            if re.match(r"^[A-Za-z0-9_-]{11}$", vid):
                return vid
        m = re.search(r"(?:v=|youtu\.be/|/(?:shorts|live|embed|v)/)([A-Za-z0-9_-]{11})", url)
        return m.group(1) if m else None
    except Exception:
        return None


GITHUB_DOMAINS = (
    "github.com",
    "raw.githubusercontent.com",
)


def is_github_url(url: str) -> bool:
    """Check if URL belongs to GitHub."""
    if not url:
        return False
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in GITHUB_DOMAINS)


def is_reddit_url(url: str) -> bool:
    """Check if URL belongs to Reddit using host and path matching."""
    if not url:
        return False
    host = _get_url_host(url)
    if any(host == d or host.endswith("." + d) for d in REDDIT_DOMAINS):
        return True
    u_lower = url.lower()
    return any(d in u_lower for d in ("reddit.com", "redd.it", "v.redd.it", "i.redd.it", "preview.redd.it", "reddit.app.link"))


def resolve_reddit_url(url: str) -> str:
    """Resolve shortened /s/, redd.it, or mobile app Reddit share URLs to canonical post URLs."""
    if not url:
        return url
    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    # Never resolve direct media endpoints (v.redd.it, i.redd.it, preview.redd.it)
    host = _get_url_host(url)
    if host in ("v.redd.it", "i.redd.it", "preview.redd.it") or host.endswith((".v.redd.it", ".i.redd.it", ".preview.redd.it")):
        return url

    needs_resolving = (
        "/s/" in url
        or host == "redd.it"
        or (host.endswith(".redd.it") and host not in ("v.redd.it", "i.redd.it", "preview.redd.it"))
        or "reddit.app.link" in url
        or "/sharing/link" in url
    )
    if needs_resolving and requests:
        mobile_ua = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
        )
        try:
            r = requests.head(url, headers={"User-Agent": mobile_ua}, allow_redirects=False, timeout=8)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                loc = r.headers["Location"]
                if loc.startswith("/"):
                    loc = f"https://www.reddit.com{loc}"
                if "reddit.com" in loc or "redd.it" in loc or "v.redd.it" in loc:
                    return loc
            elif r.status_code in (403, 405):
                r = requests.get(url, headers={"User-Agent": mobile_ua}, allow_redirects=False, stream=True, timeout=8)
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    loc = r.headers["Location"]
                    if loc.startswith("/"):
                        loc = f"https://www.reddit.com{loc}"
                    if "reddit.com" in loc or "redd.it" in loc or "v.redd.it" in loc:
                        return loc
        except Exception:
            pass
    return url


def extract_v_reddit_id(url_or_text: str) -> Optional[str]:
    """Extract direct v.redd.it or /video/ video ID if present."""
    if not url_or_text:
        return None
    m = re.search(r"(?:v\.redd\.it|/video)(?:/|%2F)([a-zA-Z0-9_-]+)", url_or_text)
    if m:
        vid = m.group(1)
        if vid.lower() not in ("hlsplaylist", "dashplaylist", "dash_1080", "dash_720", "dash_480", "dash_audio"):
            return vid
    return None


def extract_reddit_video_id(url_or_text: str) -> Optional[str]:
    """Extract Reddit video or post ID if present."""
    if not url_or_text:
        return None
    m = re.search(r"(?:v\.redd\.it|/video)(?:/|%2F)([a-zA-Z0-9_-]+)", url_or_text)
    if m:
        return m.group(1)
    m = re.search(r"/comments/([a-zA-Z0-9]+)", url_or_text)
    if m:
        return m.group(1)
    m = re.search(r"(?:://|\b)redd\.it/([a-zA-Z0-9]+)", url_or_text)
    if m:
        return m.group(1)
    return None


def is_terabox_url(url: str) -> bool:
    """Check if URL belongs to TeraBox or any of its mirror domains."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in TERABOX_DOMAINS)


def is_diskwala_url(url: str) -> bool:
    """Check if URL belongs to DiskWala."""
    host = _get_url_host(url)
    return any(host == d or host.endswith("." + d) for d in DISKWALA_DOMAINS)


def extract_diskwala_id(url: str) -> str:
    """Extract file ID or code from DiskWala URL formats."""
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        if "id" in qs and qs["id"]:
            return qs["id"][0].strip()
        path = parsed.path.strip("/")
        for prefix in ("app/", "s/", "c/", "file/", "playlist/"):
            if prefix in path:
                return path.split(prefix)[1].split("/")[0].split("?")[0].strip()
        parts = [p for p in path.split("/") if p]
        if parts:
            return parts[-1].split("?")[0].strip()
    except Exception:
        pass
    return ""


def extract_terabox_surl(url: str) -> str:
    """Extract canonical short URL key from any TeraBox link format."""
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    if "surl" in qs and qs["surl"]:
        surl = qs["surl"][0]
    elif "/s/" in parsed.path:
        surl = parsed.path.split("/s/")[1].split("/")[0].split("?")[0]
    elif "/sharing/link" in parsed.path and "surl" in qs:
        surl = qs["surl"][0]
    else:
        surl = parsed.path.strip("/").split("/")[-1]
    if surl.startswith("1"):
        surl = surl[1:]
    return surl


def render_progress_bar(percent: float, width: int = 10) -> str:
    """Generate an ASCII progress bar, e.g. [██████░░░░] 60%."""
    percent = max(0.0, min(100.0, percent))
    filled = int(round(width * percent / 100))
    bar = "█" * filled + "░" * (width - filled)
    return f"[{bar}] {percent:.0f}%"


class DownloaderError(Exception):
    """Custom exception for download errors."""
    pass


def sanitize_image_file(image_path: Path) -> Optional[Path]:
    """
    Validate that image_path is a real, decodable image and convert it to a standard,
    clean sRGB JPEG. This guarantees Telegram never rejects it with IMAGE_PROCESS_FAILED.
    """
    if not image_path or not image_path.exists() or image_path.stat().st_size < 100:
        return None
    try:
        if not Image:
            return image_path
        with Image.open(image_path) as img:
            img.load()
            w, h = img.size
            if w <= 10 or h <= 10:
                try:
                    image_path.unlink(missing_ok=True)
                except Exception:
                    pass
                return None
            ratio = max(w / h, h / w)
            if ratio > 20:  # Telegram restricts extreme aspect ratios
                try:
                    image_path.unlink(missing_ok=True)
                except Exception:
                    pass
                return None
            if img.format == "JPEG" and img.mode == "RGB" and image_path.suffix.lower() in (".jpg", ".jpeg"):
                return image_path
            if img.mode != "RGB":
                img = img.convert("RGB")
            target_path = image_path.with_suffix(".jpg")
            clean_path = image_path.with_suffix(".clean.jpg")
            img.save(clean_path, "JPEG", quality=95, subsampling=0, optimize=True)
            if target_path != image_path and image_path.exists():
                image_path.unlink(missing_ok=True)
            clean_path.replace(target_path)
            return target_path
    except Exception as e:
        logger.warning(f"Could not sanitize image {image_path}: {e}")
        try:
            image_path.unlink(missing_ok=True)
        except Exception:
            pass
        return None


def enhance_profile_avatar(image_path: Path, min_dimension: int = 1080) -> Path:
    """
    Ensure profile avatar is rendered in high-definition (HD) quality.
    If image resolution is below min_dimension (e.g. low-res thumbnail),
    upscales it using Lanczos resampling and unsharp masking for crisp clarity.
    Saves as JPEG with quality=95 and 4:4:4 chroma subsampling.
    """
    if not image_path.exists() or image_path.stat().st_size == 0:
        return image_path
    if not Image:
        return image_path
    try:
        with Image.open(image_path) as img:
            img.load()
            w, h = img.size
            if min(w, h) >= min_dimension and img.format == "JPEG" and img.mode == "RGB" and image_path.suffix.lower() in (".jpg", ".jpeg"):
                return image_path
            if img.mode != "RGB":
                img = img.convert("RGB")
            if min(w, h) < min_dimension:
                ratio = min_dimension / float(min(w, h))
                new_w = int(round(w * ratio))
                new_h = int(round(h * ratio))
                resample = getattr(Image, "Resampling", Image).LANCZOS
                img = img.resize((new_w, new_h), resample=resample)
                if ImageFilter:
                    img = img.filter(ImageFilter.UnsharpMask(radius=1.2, percent=120, threshold=2))
            clean_path = image_path.with_suffix(".hd.jpg")
            img.save(clean_path, "JPEG", quality=95, subsampling=0, optimize=True)
            if clean_path != image_path:
                image_path.unlink(missing_ok=True)
                target = image_path.with_suffix(".jpg")
                clean_path.replace(target)
                return target
            return clean_path
    except Exception as e:
        logger.warning(f"Could not enhance profile avatar {image_path}: {e}")
        return image_path


class MediaDownloader:
    """High-performance async media downloader supporting videos, photos, carousels, and audio."""

    def __init__(self, download_dir: Optional[Path] = None):
        if download_dir is None:
            self.download_dir = Path(__file__).resolve().parent / "downloads"
        else:
            self.download_dir = download_dir
        self.download_dir.mkdir(parents=True, exist_ok=True)

    def _is_valid_cookie_file(self, path: Optional[Path]) -> bool:
        """Verify that the cookie file exists, is non-empty, and has valid Netscape formatted lines."""
        if not path:
            return False
        try:
            p = Path(path)
            if not p.exists() or p.stat().st_size < 10:
                return False
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if len(line.split("\t")) == 7:
                        return True
            return False
        except Exception:
            return False

    def cleanup_stale_dirs(self, max_age_seconds: int = 7200) -> int:
        """Remove abandoned temporary download directories older than max_age_seconds."""
        removed = 0
        if not self.download_dir.exists():
            return 0
        now = time.time()
        for item in self.download_dir.iterdir():
            if not item.is_dir():
                continue
            try:
                age = now - item.stat().st_mtime
                if age > max_age_seconds:
                    shutil.rmtree(item, ignore_errors=True)
                    removed += 1
            except Exception:
                pass
        return removed

    @staticmethod
    def _get_js_runtimes() -> Dict[str, Dict[str, Any]]:
        """Detect available JS runtimes for yt-dlp EJS YouTube challenge solving."""
        runtimes: Dict[str, Dict[str, Any]] = {}

        # 1. Deno (primary runtime recommended by yt-dlp)
        deno_path = shutil.which("deno")
        if not deno_path:
            for cand in (
                Path(sys.executable).parent / "deno",
                Path.home() / ".local" / "bin" / "deno",
                Path.home() / ".deno" / "bin" / "deno",
            ):
                if cand.exists() and os.access(cand, os.X_OK):
                    deno_path = str(cand)
                    break
        if not deno_path:
            try:
                import deno as deno_pkg
                found = deno_pkg.find_deno_bin()
                if found and Path(found).exists():
                    deno_path = str(found)
            except Exception:
                pass
        if deno_path:
            runtimes["deno"] = {"path": deno_path}

        # 2. Bun
        bun_path = shutil.which("bun") or (
            str(Path.home() / ".bun" / "bin" / "bun")
            if (Path.home() / ".bun" / "bin" / "bun").exists()
            else None
        )
        if bun_path:
            runtimes["bun"] = {"path": bun_path}

        # 3. QuickJS
        qjs_path = shutil.which("qjs") or shutil.which("quickjs")
        if qjs_path:
            runtimes["quickjs"] = {"path": qjs_path}

        # 4. Node.js (yt-dlp requires Node >= 22 for EJS; also check nodejs_wheel Node 24+)
        node_candidates = []
        sys_node = shutil.which("node")
        if sys_node:
            node_candidates.append(sys_node)
        try:
            import nodejs_wheel.executable as nw_exec
            nw_root = Path(nw_exec.ROOT_DIR)
            nw_bin_dir = nw_root if os.name == "nt" else (nw_root / "bin")
            nw_exe = nw_bin_dir / ("node.exe" if os.name == "nt" else "node")
            if nw_exe.exists():
                node_candidates.insert(0, str(nw_exe))
        except Exception:
            pass

        for node_path in node_candidates:
            try:
                res = subprocess.run(
                    [node_path, "--version"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=2,
                )
                ver_str = res.stdout.strip().lstrip("v")
                major = int(ver_str.split(".")[0]) if ver_str else 0
                if major >= 22:
                    runtimes["node"] = {"path": node_path}
                    break
            except Exception:
                pass

        return runtimes or {"deno": {}}

    @staticmethod
    def _make_ytdlp_progress_hook(
        progress_callback: Optional[Callable[[Dict[str, Any]], None]],
    ) -> List[Callable[[Dict[str, Any]], None]]:
        """Build a yt-dlp progress hook list wrapping progress_callback."""
        if not progress_callback:
            return []

        def _hook(d: Dict[str, Any]) -> None:
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                speed = d.get("speed") or 0
                eta = d.get("eta") or 0
                percent = (downloaded / total * 100) if total > 0 else 0
                progress_callback({
                    "percent": percent,
                    "downloaded": downloaded,
                    "total": total,
                    "speed": speed,
                    "eta": eta,
                })

        return [_hook]

    def _stream_download_file(
        self,
        url: str,
        out_path: Path,
        headers: Dict[str, str],
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
        timeout: int = 60,
        expected_size: int = 0,
    ) -> Path:
        """Stream an HTTP response to disk with 512 KB buffering and throttled progress updates."""
        with requests.get(url, headers=headers, stream=True, timeout=timeout) as resp:
            resp.raise_for_status()
            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/html" in ctype and out_path.suffix.lower() not in (".html", ".htm"):
                raise DownloaderError("Upstream returned an HTML verification page instead of media.")
            total_bytes = int(resp.headers.get("content-length", 0)) or expected_size
            downloaded = 0
            last_t = time.time()
            last_bytes = 0

            with open(out_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                    if not chunk:
                        continue
                    if downloaded == 0:
                        head_sniff = chunk[:64].lstrip().lower()
                        if head_sniff.startswith((b"<!doctype", b"<html")) and out_path.suffix.lower() not in (".html", ".htm"):
                            raise DownloaderError("Upstream returned an HTML error page instead of media.")
                    f.write(chunk)
                    downloaded += len(chunk)
                    cur_t = time.time()
                    if progress_callback and (cur_t - last_t >= 1.5 or (total_bytes and downloaded >= total_bytes)):
                        elapsed = cur_t - last_t
                        speed = (downloaded - last_bytes) / elapsed if elapsed > 0 else 0
                        pct = (downloaded / total_bytes * 100) if total_bytes > 0 else 0
                        rem = (total_bytes - downloaded) if total_bytes > 0 else 0
                        eta = rem / speed if speed > 0 else 0
                        last_t = cur_t
                        last_bytes = downloaded
                        progress_callback({
                            "percent": pct,
                            "downloaded": downloaded,
                            "total": total_bytes,
                            "speed": speed,
                            "eta": eta,
                        })
        return out_path

    def _split_audio_into_parts(
        self,
        input_path: Path,
        temp_dir: Path,
        target_part_size_mb: Optional[float] = None,
        duration: float = 0,
    ) -> List[Path]:
        """Split an oversized audio file into sequential playable parts via FFmpeg stream copy."""
        if not input_path.exists():
            return []
        active_limit = config.get_max_upload_mb() if hasattr(config, "get_max_upload_mb") else float(config.MAX_FILE_SIZE_MB)
        limit_mb = target_part_size_mb or (44.0 if active_limit <= 50.0 else min(active_limit - 50.0, 1950.0))
        filesize_mb = input_path.stat().st_size / (1024 * 1024)
        if filesize_mb <= limit_mb:
            return [input_path]

        if duration <= 0:
            duration = self._get_file_duration(input_path) or max(60.0, filesize_mb * 40.0)
        num_parts = max(2, int(math.ceil(filesize_mb / limit_mb)))
        segment_time = max(15, int((duration / num_parts) * 0.90))
        safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", input_path.stem)[:32] or "audio"
        ext = input_path.suffix.lower() or ".mp3"
        split_pattern = temp_dir / f"part_%03d_{safe_stem}{ext}"
        cmd = [
            FFMPEG_EXE, "-y", "-i", str(input_path),
            "-c", "copy", "-f", "segment",
            "-segment_time", str(segment_time),
            "-reset_timestamps", "1",
            str(split_pattern),
        ]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600)
            parts = sorted(
                p for p in temp_dir.glob(f"part_*{ext}")
                if p.is_file() and p != input_path and p.stat().st_size > 0
            )
            if parts:
                return parts
        except Exception as e:
            logger.warning("Audio splitting failed: %s", e)
        return [input_path]

    def _split_file_into_parts(
        self,
        input_path: Path,
        temp_dir: Path,
        target_part_size_mb: Optional[float] = None,
    ) -> List[Path]:
        """Split an oversized archive/document into sequential binary parts under upload ceiling."""
        if not input_path.exists():
            return []
        active_limit = config.get_max_upload_mb() if hasattr(config, "get_max_upload_mb") else float(config.MAX_FILE_SIZE_MB)
        limit_mb = target_part_size_mb or (44.0 if active_limit <= 50.0 else min(active_limit - 50.0, 1950.0))
        chunk_limit_bytes = int(limit_mb * 1024 * 1024)
        total_size = input_path.stat().st_size
        if total_size <= chunk_limit_bytes:
            return [input_path]

        parts: List[Path] = []
        part_idx = 1
        with open(input_path, "rb") as src:
            while True:
                remaining = chunk_limit_bytes
                part_path = temp_dir / f"{input_path.name}.part{part_idx:03d}"
                written = 0
                with open(part_path, "wb") as dst:
                    while remaining > 0:
                        buf = src.read(min(STREAM_CHUNK_SIZE, remaining))
                        if not buf:
                            break
                        dst.write(buf)
                        written += len(buf)
                        remaining -= len(buf)
                if written == 0:
                    part_path.unlink(missing_ok=True)
                    break
                parts.append(part_path)
                part_idx += 1
        return parts or [input_path]

    def _enforce_size_or_split(
        self,
        target_file: Path,
        temp_dir: Path,
        duration: float = 0,
        media_type: str = "video",
        platform_label: str = "Media",
    ) -> Tuple[Path, List[Path], bool, bool, float]:
        """Ensure downloaded media fits active Telegram upload limit via lossless splitting (video, audio, or document)."""
        active_limit = config.get_max_upload_mb() if hasattr(config, "get_max_upload_mb") else float(config.MAX_FILE_SIZE_MB)
        filesize_mb = target_file.stat().st_size / (1024 * 1024)
        out_files = [target_file]
        is_compressed = False
        is_split = False

        if filesize_mb <= active_limit:
            return target_file, out_files, is_compressed, is_split, filesize_mb

        if media_type == "video":
            if config.ENABLE_VIDEO_COMPRESSION:
                logger.info(
                    "%s video (%.1f MB) exceeds limit (%.0f MB); attempting compression...",
                    platform_label,
                    filesize_mb,
                    active_limit,
                )
                compressed = self._compress_video_to_fit(target_file, temp_dir, duration=duration)
                if compressed and compressed.exists():
                    target_file = compressed
                    out_files = [target_file]
                    filesize_mb = target_file.stat().st_size / (1024 * 1024)
                    is_compressed = True

            if not is_compressed and config.AUTO_SPLIT_OVERSIZED_VIDEOS:
                split_parts = self._split_video_into_parts(
                    target_file,
                    temp_dir,
                    target_part_size_mb=(44.0 if active_limit <= 50.0 else None),
                    duration=duration,
                )
                if len(split_parts) > 1:
                    out_files = split_parts
                    target_file = split_parts[0]
                    is_split = True
                    logger.info("Auto-split %s video into %d parts", platform_label, len(split_parts))
                    return target_file, out_files, is_compressed, is_split, filesize_mb

            if not is_compressed:
                dur_mins = int(duration // 60) if duration else 0
                dur_msg = f" (~{dur_mins} mins)" if dur_mins > 0 else ""
                raise DownloaderError(
                    f"{platform_label} video is {filesize_mb:.1f} MB, which exceeds the {active_limit:.0f} MB upload limit{dur_msg}."
                )
        elif media_type == "audio":
            split_parts = self._split_audio_into_parts(target_file, temp_dir, duration=duration)
            if len(split_parts) > 1:
                return split_parts[0], split_parts, False, True, filesize_mb
        elif media_type == "album":
            # Albums/carousels deliver items individually without size-sum blocking or binary .part chunking
            return target_file, out_files, False, False, filesize_mb
        else:
            split_parts = self._split_file_into_parts(target_file, temp_dir)
            if len(split_parts) > 1:
                return split_parts[0], split_parts, False, True, filesize_mb

        return target_file, out_files, is_compressed, is_split, filesize_mb

    def _package_media_files(
        self,
        media_files: List[Path],
        temp_dir: Path,
        title: str,
        uploader: str,
        duration: int = 0,
        thumbnail: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Package one or more local media files into the standard downloader result dict."""
        if len(media_files) == 1:
            target = media_files[0]
            mb = target.stat().st_size / (1024 * 1024)
            is_vid = target.suffix.lower() in VIDEO_EXTS
            thumb_file = self._extract_video_thumbnail(target, temp_dir) if is_vid else None
            return {
                "type": "video" if is_vid else "photo",
                "file_path": target,
                "file_paths": [target],
                "dir_path": temp_dir,
                "title": title,
                "uploader": uploader,
                "duration": duration,
                "thumbnail": thumbnail,
                "thumb_file": thumb_file,
                "filesize_mb": mb,
            }

        mb = sum(f.stat().st_size for f in media_files) / (1024 * 1024)
        return {
            "type": "album",
            "file_path": media_files[0],
            "file_paths": media_files,
            "dir_path": temp_dir,
            "title": title,
            "uploader": uploader,
            "duration": 0,
            "thumbnail": thumbnail,
            "filesize_mb": mb,
        }

    def _get_ydl_base_opts(
        self,
        use_cookies: bool = True,
        youtube_clients: Optional[List[str]] = None,
        use_impersonate: bool = False,
        for_audio: bool = False,
        target_url: str = "",
    ) -> Dict[str, Any]:
        """Base options for yt-dlp with EJS JS-runtime detection and resilient platform settings."""
        opts: Dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "restrictfilenames": True,
            "windowsfilenames": True,
            "trim_file_name": 50,
            "socket_timeout": 60,
            "retries": 10,
            "fragment_retries": 10,
            "concurrent_fragment_downloads": 4,
            "ffmpeg_location": FFMPEG_EXE,
            "js_runtimes": self._get_js_runtimes(),
            "remote_components": ["ejs:github"],
        }
        if not for_audio:
            opts["postprocessor_args"] = {
                "ffmpeg": ["-movflags", "+faststart"],
            }

        yt_proxy = getattr(config, "YOUTUBE_PROXY", "").strip()
        if yt_proxy and (not target_url or is_youtube_url(target_url)):
            opts["proxy"] = yt_proxy

        # Check for valid cookies file
        cookie_file = getattr(config, "COOKIES_FILE", None)
        if use_cookies and self._is_valid_cookie_file(cookie_file):
            opts["cookiefile"] = str(cookie_file)

        if use_impersonate:
            try:
                from yt_dlp.networking.impersonate import ImpersonateTarget
                opts["impersonate"] = ImpersonateTarget.from_str("chrome")
            except Exception:
                pass

        extractor_args: Dict[str, Dict[str, Any]] = {}
        if not target_url or is_instagram_url(target_url):
            extractor_args["instagram"] = {"app_id": ["ios", "web"]}
        if youtube_clients:
            extractor_args["youtube"] = {"player_client": youtube_clients}
        if extractor_args:
            opts["extractor_args"] = extractor_args

        return opts

    def _extract_video_thumbnail(self, video_path: Path, temp_dir: Path) -> Optional[Path]:
        """Extract a crisp preview frame from video using FFmpeg for Telegram."""
        thumb_path = temp_dir / f"thumb_{video_path.stem}.jpg"
        try:
            cmd = [
                FFMPEG_EXE, "-y",
                "-ss", "00:00:01",
                "-i", str(video_path),
                "-vframes", "1",
                "-vf", "scale='min(640,iw)':-2",
                "-q:v", "2",
                str(thumb_path),
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)
            if thumb_path.exists() and thumb_path.stat().st_size > 0:
                return thumb_path
        except Exception:
            pass
        return None

    def _download_pinterest(self, url: str, temp_dir: Path) -> Dict[str, Any]:
        """Download Pinterest image or video pin using direct extraction or pinterest-downloader."""
        if not Pinterest:
            raise DownloaderError("Pinterest downloader library is not installed.")

        url = resolve_pinterest_url(url)
        p = Pinterest()

        # 1. Try to inspect pin metadata first to extract direct 720p MP4 or high-res photo
        try:
            pin_res = p.get_pin(url)
            if pin_res.get("ok"):
                pin_data = pin_res.get("pin", {})
                title = pin_data.get("title") or pin_data.get("description") or "Pinterest Pin"
                author = pin_res.get("author", {}).get("username") or "Pinterest"

                # Check for direct MP4 video stream
                if pin_data.get("media_type") == "video":
                    formats = (pin_data.get("video") or {}).get("formats") or []
                    mp4_formats = [f for f in formats if ".mp4" in f.get("url", "").lower()]
                    if mp4_formats:
                        p1080 = [f for f in mp4_formats if "1080p" in f.get("url", "").lower() or f.get("quality") in ("V_EXP6", "V_1080P")]
                        p720 = [f for f in mp4_formats if "720p" in f.get("url", "").lower() or f.get("quality") in ("V_EXP7", "V_720P")]
                        best_vid = p1080[0] if p1080 else (p720[0] if p720 else mp4_formats[0])
                        vid_url = best_vid.get("url")
                        if vid_url:
                            vid_path = temp_dir / f"{pin_data.get('id', 'pin')}.mp4"
                            headers = {
                                "User-Agent": (
                                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
                                )
                            }
                            resp = requests.get(vid_url, headers=headers, stream=True, timeout=120)
                            if resp.status_code == 200:
                                with open(vid_path, "wb") as f:
                                    for chunk in resp.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                                        if chunk:
                                            f.write(chunk)
                                vid_path, out_parts, is_comp, is_split, mb = self._enforce_size_or_split(
                                    vid_path, temp_dir, duration=0, media_type="video", platform_label="Pinterest"
                                )
                                return {
                                    "type": "video",
                                    "file_path": vid_path,
                                    "file_paths": out_parts,
                                    "dir_path": temp_dir,
                                    "title": title,
                                    "uploader": author,
                                    "duration": (pin_data.get("video") or {}).get("duration", 0) / 1000,
                                    "thumbnail": (pin_data.get("video") or {}).get("poster"),
                                    "is_compressed": is_comp,
                                    "is_split": is_split,
                                    "filesize_mb": mb,
                                }
        except Exception as e:
            logger.debug("Direct Pinterest inspection error: %s", e)

        # 2. Download via download_pin
        res = p.download_pin(url, path=str(temp_dir))
        if not res.get("ok"):
            err = res.get("error", {}).get("message") or "Failed to download Pinterest pin"
            raise DownloaderError(f"Pinterest error: {err}")

        downloaded_path = Path(res.get("path"))
        if not downloaded_path.exists():
            files = list(temp_dir.glob("*"))
            if not files:
                raise DownloaderError("No Pinterest file saved.")
            downloaded_path = files[0]

        # Strictly determine output type by actual saved file extension
        out_type = "video" if downloaded_path.suffix.lower() in VIDEO_EXTS else "photo"
        downloaded_path, out_parts, is_comp, is_split, filesize_mb = self._enforce_size_or_split(
            downloaded_path, temp_dir, duration=0, media_type=out_type, platform_label="Pinterest"
        )

        return {
            "type": out_type,
            "file_path": downloaded_path,
            "file_paths": out_parts,
            "dir_path": temp_dir,
            "title": "Pinterest Pin",
            "uploader": "Pinterest",
            "duration": 0,
            "thumbnail": None,
            "is_compressed": is_comp,
            "is_split": is_split,
            "filesize_mb": filesize_mb,
        }

    def _download_twitter(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """Download Twitter/X post photos or videos via fxTwitter, vxTwitter, and Syndication APIs."""
        if not requests:
            return None

        # Resolve t.co short links upfront
        if _get_url_host(url) == "t.co":
            try:
                r_exp = requests.head(url, allow_redirects=True, timeout=6)
                if r_exp.url:
                    url = r_exp.url
            except Exception:
                pass

        m = re.search(r"status/(\d+)", url)
        if not m:
            return None
        tid = m.group(1)

        user_m = re.search(r"(?:twitter\.com|x\.com)/([A-Za-z0-9_]+)/status/\d+", url)
        screen_name = user_m.group(1) if user_m else ""

        headers = {
            "User-Agent": "TelegramBot (like TwitterBot)",
            "Accept": "application/json, text/plain, */*",
        }

        # Multiple resilient API endpoints (fxtwitter, vxtwitter, syndication)
        endpoints = []
        if screen_name and screen_name.lower() != "i":
            endpoints.append(f"https://api.fxtwitter.com/{screen_name}/status/{tid}")
        endpoints.extend([
            f"https://api.fxtwitter.com/status/{tid}",
            f"https://api.fxtwitter.com/i/status/{tid}",
            f"https://api.vxtwitter.com/{screen_name or 'Twitter'}/status/{tid}",
            f"https://cdn.syndication.twimg.com/tweet-result?id={tid}&token=x",
        ])

        data = None
        for endpoint in endpoints:
            try:
                resp = requests.get(endpoint, headers=headers, timeout=5.0)
                if resp.status_code == 200:
                    try:
                        res_json = resp.json()
                        if res_json and isinstance(res_json, dict):
                            if "mediaDetails" in res_json or "tweet" in res_json or "media_extended" in res_json or "mediaURLs" in res_json:
                                data = res_json
                                break
                    except Exception:
                        pass
            except Exception:
                continue

        if not data:
            return None

        try:
            tw = data.get("tweet") or data
            media = tw.get("media") or {}
            title = tw.get("text") or data.get("text") or "X / Twitter Post"
            uploader = (
                (tw.get("author") or {}).get("name")
                or (tw.get("user") or {}).get("name")
                or data.get("user_name")
                or (tw.get("author") or {}).get("screen_name")
                or (tw.get("user") or {}).get("screen_name")
                or "X (Twitter)"
            )

            # Effective upload limit for a single file on Telegram
            active_limit = config.get_max_upload_mb() if hasattr(config, "get_max_upload_mb") else (2000.0 if config.LOCAL_BOT_API_URL else 50.0)
            upload_limit_mb = 48.0 if active_limit <= 50.0 else (active_limit - 10.0)

            # Helper to pick the absolute highest bitrate MP4 variant (4K, 1080p, 720p)
            # that fits within the Telegram upload limit (or highest available if all fit / none fit)
            def _select_best_twitter_video_url(item: Dict[str, Any]) -> str:
                candidates = []
                dur = float(item.get("duration") or 0)
                for fmt in item.get("formats", []):
                    u = fmt.get("url")
                    if not u or ".m3u8" in u.lower() or fmt.get("container") == "m3u8":
                        continue
                    candidates.append((int(fmt.get("bitrate") or 0), u))

                for var in item.get("variants", []):
                    u = var.get("url")
                    if not u or ".m3u8" in u.lower() or "mpegurl" in (var.get("content_type") or "").lower():
                        continue
                    candidates.append((int(var.get("bitrate") or 0), u))

                if candidates:
                    candidates.sort(key=lambda c: c[0], reverse=True)
                    # If duration is known, prioritize the highest bitrate variant that safely fits under upload limit
                    if dur > 0:
                        fitting = [
                            c for c in candidates
                            if c[0] > 0 and ((c[0] * dur) / (8 * 1024 * 1024)) <= upload_limit_mb
                        ]
                        if fitting:
                            return fitting[0][1]
                    elif active_limit <= 50.0:
                        # Cloud API mode with unknown duration: pick the highest quality under 3.5 Mbps to avoid 413
                        safe_cloud = [c for c in candidates if 0 < c[0] <= 3500000]
                        if safe_cloud:
                            return safe_cloud[0][1]
                    # If all exceed limit or in 2GB local mode, pick the highest candidate
                    return candidates[0][1]

                u = item.get("url") or ""
                if ".m3u8" not in u.lower():
                    return u
                return ""

            # Helper to ensure Twimg photos are downloaded in original uncompressed resolution
            def _upgrade_twimg_photo_url(u: str) -> str:
                if not u:
                    return ""
                if "twimg.com" in u:
                    if "name=" in u:
                        u = re.sub(r"name=[a-zA-Z0-9_]+", "name=orig", u)
                    else:
                        sep = "&" if "?" in u else "?"
                        u = f"{u}{sep}name=orig"
                return u

            raw_items: List[Dict[str, Any]] = []

            # 1. Standard fxtwitter media structure
            if isinstance(media, dict) and media.get("all"):
                raw_items = list(media.get("all", []))
            elif isinstance(media, dict) and (media.get("videos") or media.get("photos")):
                for v in media.get("videos", []):
                    v_item = dict(v)
                    v_item["type"] = "video"
                    raw_items.append(v_item)
                for p in media.get("photos", []):
                    p_item = dict(p)
                    p_item["type"] = "photo"
                    raw_items.append(p_item)

            # 2. vxTwitter media_extended or mediaURLs fallback
            if not raw_items:
                extended = data.get("media_extended") or tw.get("media_extended") or []
                for item in extended:
                    itype = item.get("type")
                    if itype in ("image", "photo"):
                        raw_items.append({"type": "photo", "url": item.get("url")})
                    elif itype in ("video", "gif"):
                        raw_items.append({
                            "type": "video",
                            "url": item.get("url"),
                            "duration": item.get("duration", 0),
                            "thumbnail_url": item.get("thumbnail_url"),
                            "variants": item.get("variants") or item.get("formats"),
                        })

                if not raw_items:
                    urls = data.get("mediaURLs") or tw.get("mediaURLs") or []
                    for u in urls:
                        if ".mp4" in u.lower():
                            raw_items.append({"type": "video", "url": u})
                        else:
                            raw_items.append({"type": "photo", "url": u})

            # 3. Twitter Syndication API (mediaDetails) fallback
            if not raw_items:
                for md in (data.get("mediaDetails") or tw.get("mediaDetails") or []):
                    mtype = md.get("type")
                    if mtype in ("video", "animated_gif"):
                        vinfo = md.get("video_info") or {}
                        raw_items.append({
                            "type": "video",
                            "url": "",
                            "duration": (vinfo.get("duration_millis") or 0) / 1000.0,
                            "thumbnail_url": md.get("media_url_https"),
                            "variants": vinfo.get("variants") or [],
                        })
                    elif md.get("media_url_https"):
                        raw_items.append({"type": "photo", "url": md.get("media_url_https")})

            if not raw_items:
                return None

            def _download_item(idx: int, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                itype = item.get("type")
                is_video = (itype in ("video", "gif")) or (".mp4" in (item.get("url") or "").lower())
                if is_video:
                    vid_url = _select_best_twitter_video_url(item)
                    if not vid_url:
                        return None
                    fpath = temp_dir / f"{tid}_{idx}.mp4"
                    r = requests.get(vid_url, headers=headers, stream=True, timeout=30)
                    if r.status_code == 200:
                        with open(fpath, "wb") as f:
                            for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                                if chunk:
                                    f.write(chunk)
                        return {
                            "type": "video",
                            "file": fpath,
                            "duration": int(item.get("duration") or 0),
                            "thumbnail": item.get("thumbnail_url"),
                        }
                else:
                    p_url = _upgrade_twimg_photo_url(item.get("url") or "")
                    if not p_url:
                        return None
                    ext = ".png" if ".png" in p_url.lower() else (".webp" if ".webp" in p_url.lower() else ".jpg")
                    fpath = temp_dir / f"{tid}_{idx}{ext}"
                    r = requests.get(p_url, headers=headers, timeout=20)
                    if r.status_code == 200 and r.content:
                        with open(fpath, "wb") as f:
                            f.write(r.content)
                        valid_img = sanitize_image_file(fpath)
                        if valid_img:
                            return {
                                "type": "photo",
                                "file": valid_img,
                                "duration": 0,
                                "thumbnail": p_url,
                            }
                return None

            # Concurrently download items
            downloaded: List[Dict[str, Any]] = []
            if len(raw_items) == 1:
                res = _download_item(0, raw_items[0])
                if res:
                    downloaded.append(res)
            else:
                max_w = min(len(raw_items), 5)
                with ThreadPoolExecutor(max_workers=max_w) as pool:
                    futures = [pool.submit(_download_item, idx, itm) for idx, itm in enumerate(raw_items)]
                    for fut in futures:
                        try:
                            res = fut.result()
                            if res:
                                downloaded.append(res)
                        except Exception as e:
                            logger.debug("Failed downloading twitter item: %s", e)

            if not downloaded:
                return None

            if len(downloaded) == 1:
                first = downloaded[0]
                target_file = first["file"]
                is_vid = first["type"] == "video"
                duration = first.get("duration", 0)
                is_compressed = False
                is_split = False
                out_files = [target_file]

                if is_vid:
                    target_file, out_files, is_compressed, is_split, mb = self._enforce_size_or_split(
                        target_file,
                        temp_dir,
                        duration=duration,
                        media_type="video",
                        platform_label="Twitter",
                    )
                else:
                    mb = target_file.stat().st_size / (1024 * 1024)

                thumb_file = self._extract_video_thumbnail(target_file, temp_dir) if is_vid else None
                return {
                    "type": "video" if is_vid else "photo",
                    "file_path": target_file,
                    "file_paths": out_files,
                    "dir_path": temp_dir,
                    "title": title,
                    "uploader": uploader,
                    "duration": duration,
                    "thumbnail": first.get("thumbnail"),
                    "thumb_file": thumb_file,
                    "filesize_mb": mb,
                    "is_compressed": is_compressed,
                    "is_split": is_split,
                }
            else:
                files = [d["file"] for d in downloaded if d.get("file") and Path(d["file"]).exists()]
                if not files:
                    return None
                mb = sum(f.stat().st_size for f in files) / (1024 * 1024)
                return {
                    "type": "album",
                    "file_path": files[0],
                    "file_paths": files,
                    "dir_path": temp_dir,
                    "title": title,
                    "uploader": uploader,
                    "duration": 0,
                    "thumbnail": downloaded[0].get("thumbnail"),
                    "filesize_mb": mb,
                }
        except DownloaderError:
            raise
        except Exception as e:
            logger.warning("Error in Twitter extraction: %s", e)

        return None

    _TERABOX_TB_CACHE: Dict[str, Any] = {"ts": 0.0, "cfg": None}

    @staticmethod
    def _create_cloud_session():
        """Create an HTTP session with Chrome TLS fingerprint when curl_cffi is available."""
        if cffi_requests:
            try:
                return cffi_requests.Session(impersonate="chrome124")
            except Exception:
                pass
        return requests.Session()

    @staticmethod
    def _load_terabox_ndus() -> str:
        """Read optional TeraBox `ndus` session cookie from env or cookies file."""
        raw_cookie = os.getenv("TERABOX_COOKIE", "").strip() or os.getenv("NDUS", "").strip()
        if raw_cookie:
            if "ndus=" in raw_cookie:
                return raw_cookie.split("ndus=")[1].split(";")[0].strip()
            return raw_cookie
        cookies_path = getattr(config, "COOKIES_FILE", None)
        if cookies_path and Path(cookies_path).exists():
            try:
                with open(cookies_path, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if "ndus" not in line:
                            continue
                        if "\t" in line:
                            parts = line.strip().split("\t")
                            if len(parts) >= 7 and "ndus" in parts[5]:
                                return parts[6].strip()
                        elif "ndus=" in line:
                            return line.split("ndus=")[1].split(";")[0].split()[0].strip()
            except Exception:
                pass
        return ""

    @staticmethod
    def _extract_terabox_tokens(html_text: str) -> Tuple[str, str]:
        """Extract (jsToken, dp_logid) from TeraBox share HTML."""
        js_token = ""
        m = re.search(r'fn%28%22([A-Fa-f0-9]+)%22%29', html_text)
        if m:
            js_token = m.group(1)
        elif "fn%28%22" in html_text and "%22%29" in html_text:
            js_token = html_text.split("fn%28%22")[1].split("%22%29")[0]
        if not js_token:
            m2 = re.search(r'eval\(decodeURIComponent\(`([^`]+)`\)\)', html_text)
            if m2:
                decoded = unquote(m2.group(1))
                m3 = re.search(r'fn\("([A-Fa-f0-9]+)"\)', decoded)
                if m3:
                    js_token = m3.group(1)
        if not js_token and "jsToken" in html_text:
            js_m = re.search(r'jsToken\s*[:=]\s*["\']([^"\']+)["\']', html_text)
            if js_m:
                js_token = js_m.group(1)

        log_m = re.search(r'dp-logid=([0-9]+)', html_text)
        dp_logid = log_m.group(1) if log_m else str(random.randint(400_000_000_000_000_000, 999_999_999_999_999_999))
        return js_token.strip(), dp_logid

    @staticmethod
    def _pick_primary_cloud_file(items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Choose the primary downloadable media/archive item from a TeraBox file list."""
        files = [x for x in (items or []) if isinstance(x, dict) and str(x.get("isdir", "0")) != "1"]
        if not files:
            return None

        def _score(item: Dict[str, Any]) -> Tuple[int, int]:
            name = (item.get("server_filename") or item.get("filename") or item.get("file_name") or "").lower()
            ext = Path(name).suffix
            is_primary = 1 if (ext in VIDEO_EXTS or ext in AUDIO_EXTS or ext in IMAGE_EXTS or ext in {".zip", ".rar", ".7z", ".apk", ".pdf"}) else 0
            try:
                sz = int(item.get("size") or item.get("size_bytes") or 0)
            except Exception:
                sz = 0
            return (is_primary, sz)

        return max(files, key=_score)

    @classmethod
    def _get_terabox_worker_config(cls) -> Dict[str, Any]:
        """Dynamically fetch & cache the active backend config from terabox.hnn.workers.dev."""
        now = time.time()
        cached = cls._TERABOX_TB_CACHE.get("cfg")
        if cached and (now - cls._TERABOX_TB_CACHE.get("ts", 0.0)) < 900:
            return cached

        cfg: Dict[str, Any] = {
            "base": "https://tbx.indexsubtitle.cc",
            "key": "",
            "workers": [],
            "wkey": "tbpx",
        }
        try:
            sess = cls._create_cloud_session()
            r = sess.get("https://terabox.hnn.workers.dev/", timeout=8)
            if r.status_code == 200 and r.text:
                m_base = re.search(r'base:\s*"([^"]+)"', r.text)
                m_key = re.search(r'key:\s*"([^"]+)"', r.text)
                m_wkey = re.search(r'wkey:\s*"([^"]+)"', r.text)
                workers = re.findall(r'"(https://[^"]+\.workers\.dev)"', r.text)
                if m_base:
                    cfg["base"] = m_base.group(1).rstrip("/")
                if m_key:
                    cfg["key"] = m_key.group(1)
                if m_wkey:
                    cfg["wkey"] = m_wkey.group(1)
                if workers:
                    cfg["workers"] = workers
                cls._TERABOX_TB_CACHE = {"ts": now, "cfg": cfg}
        except Exception as e:
            logger.debug("Failed refreshing terabox.hnn config: %s", e)
        return cfg

    @staticmethod
    def _terabox_fetch_share_items(
        sess: Any,
        web_host: str,
        surl: str,
        headers: Dict[str, str],
        ndus_cookie: str,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], str, str, str]:
        """Resolve shorturlinfo (and subfolders if root is a folder) on a TeraBox host."""
        referer = f"https://{web_host}/wap/share/filelist?surl={surl}&clearCache=1"
        req_headers = {
            "User-Agent": headers["User-Agent"],
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if ndus_cookie:
            req_headers["Cookie"] = f"ndus={ndus_cookie}"

        page_resp = sess.get(referer, headers=req_headers, timeout=10, allow_redirects=True)
        if page_resp.status_code != 200 or not page_resp.text:
            return None, [], "", "", referer
        js_token, dp_logid = MediaDownloader._extract_terabox_tokens(page_resp.text)
        if not js_token:
            return None, [], "", "", referer

        shorturl_param = surl if surl.startswith("1") else f"1{surl}"
        api_headers = {
            "User-Agent": headers["User-Agent"],
            "Accept": "application/json, text/plain, */*",
            "Referer": page_resp.url or referer,
            "Origin": f"https://{web_host}",
        }
        if ndus_cookie:
            api_headers["Cookie"] = f"ndus={ndus_cookie}"

        info_resp = sess.get(
            f"https://{web_host}/api/shorturlinfo",
            params={
                "app_id": "250528",
                "shorturl": shorturl_param,
                "root": "1",
                "web": "1",
                "channel": "dubox",
                "clienttype": "0",
                "jsToken": js_token,
                "dp-logid": dp_logid,
            },
            headers=api_headers,
            timeout=10,
        )
        info = info_resp.json() if info_resp.status_code == 200 else {}
        items = list(info.get("list") or []) if info.get("errno") == 0 else []

        # Also attempt /share/list to pick up dlink (works when ndus cookie is active)
        list_items: List[Dict[str, Any]] = []
        try:
            list_resp = sess.get(
                f"https://{web_host}/share/list",
                params={
                    "app_id": "250528",
                    "web": "1",
                    "channel": "dubox",
                    "clienttype": "0",
                    "jsToken": js_token,
                    "dp-logid": dp_logid,
                    "page": "1",
                    "num": "50",
                    "by": "name",
                    "order": "asc",
                    "site_referer": page_resp.url or referer,
                    "shorturl": surl.lstrip("1") if surl.startswith("1") and len(surl) > 1 else surl,
                    "root": "1",
                },
                headers=api_headers,
                timeout=10,
            )
            if list_resp.status_code == 200:
                ldata = list_resp.json()
                if ldata.get("errno") == 0 and isinstance(ldata.get("list"), list):
                    list_items = ldata["list"]
        except Exception:
            pass

        combined = list_items or items
        # Walk up to 2 folder levels if root contains only directories
        depth = 0
        while combined and not MediaDownloader._pick_primary_cloud_file(combined) and depth < 2:
            depth += 1
            dirs = [d for d in combined if str(d.get("isdir", "0")) == "1" and d.get("path")]
            if not dirs:
                break
            sub_items: List[Dict[str, Any]] = []
            for d in dirs[:3]:
                try:
                    sub_r = sess.get(
                        f"https://{web_host}/share/list",
                        params={
                            "app_id": "250528",
                            "shorturl": surl.lstrip("1") if surl.startswith("1") and len(surl) > 1 else surl,
                            "dir": d["path"],
                            "root": "0",
                            "page": "1",
                            "num": "50",
                            "jsToken": js_token,
                            "dp-logid": dp_logid,
                        },
                        headers=api_headers,
                        timeout=8,
                    )
                    if sub_r.status_code == 200:
                        sd = sub_r.json()
                        if sd.get("errno") == 0 and isinstance(sd.get("list"), list):
                            sub_items.extend(sd["list"])
                except Exception:
                    pass
            if sub_items:
                combined = sub_items
            else:
                break

        return info, combined, js_token, dp_logid, page_resp.url or referer

    def _download_terabox_hls(
        self,
        sess: Any,
        web_host: str,
        share_meta: Dict[str, Any],
        file_meta: Dict[str, Any],
        referer: str,
        user_agent: str,
        out_path: Path,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Path]:
        """Download & concatenate TeraBox video segments via cookie-less /share/streaming HLS."""
        shareid = share_meta.get("shareid")
        uk = share_meta.get("uk")
        sign = share_meta.get("sign")
        timestamp = share_meta.get("timestamp")
        fs_id = file_meta.get("fs_id")
        if not (shareid and uk and sign and timestamp and fs_id):
            return None

        qualities = (
            "M3U8_AUTO_1080",
            "M3U8_AUTO_720",
            "M3U8_AUTO_480",
            "M3U8_AUTO_360",
            "M3U8_FLV_264_480",
            "M3U8_FLV_264_360",
        )
        hdrs = {"User-Agent": user_agent, "Referer": referer, "Accept": "*/*"}

        def _query_m3u8(quality: str) -> str:
            logid = str(random.randint(400_000_000_000_000_000, 999_999_999_999_999_999))
            qurl = f"https://{web_host}/share/streaming?" + urlencode({
                "uk": str(uk),
                "shareid": str(shareid),
                "type": quality,
                "fid": str(fs_id),
                "sign": str(sign),
                "timestamp": str(timestamp),
                "jsToken": "",
                "esl": "1",
                "isplayer": "1",
                "ehps": "1",
                "clienttype": "0",
                "app_id": "250528",
                "web": "1",
                "channel": "dubox",
                "dp-logid": logid,
            })
            r = sess.get(qurl, headers=hdrs, timeout=15)
            return r.text.strip() if r.status_code == 200 else ""

        working_quality = None
        first_m3u8 = ""
        for q in qualities:
            try:
                txt = _query_m3u8(q)
                if txt.startswith("#EXTM3U") and "\nhttp" in txt:
                    working_quality = q
                    first_m3u8 = txt
                    break
            except Exception:
                continue

        if not working_quality:
            return None

        logger.info("TeraBox cookie-less HLS stream unlocked at %s via %s", working_quality, web_host)

        def _parse_chunks(m3u8_text: str) -> Tuple[List[Tuple[int, str, int]], List[str]]:
            indexed: List[Tuple[int, str, int]] = []
            raw_segs: List[str] = []
            for line in m3u8_text.splitlines():
                seg = line.strip()
                if not seg or seg.startswith("#"):
                    continue
                raw_segs.append(seg)
                parsed = urlparse(seg)
                p = parse_qs(parsed.query, keep_blank_values=True)
                ts_size = int((p.get("ts_size") or ["0"])[0] or 0)
                idx_m = re.search(r"_(\d+)_ts/", parsed.path)
                if idx_m and ts_size > 0:
                    c_idx = int(idx_m.group(1))
                    flat_q = {k: v[0] for k, v in p.items()}
                    flat_q["range"] = f"0-{ts_size - 1}"
                    flat_q["len"] = str(ts_size)
                    full_url = urlunparse(parsed._replace(query=urlencode(flat_q)))
                    indexed.append((c_idx, full_url, ts_size))
            return indexed, raw_segs

        known: Dict[int, Tuple[int, str, int]] = {}
        init_indexed, init_raw = _parse_chunks(first_m3u8)

        # Standard non-indexed HLS playlist: delegate directly to ffmpeg
        if not init_indexed and init_raw:
            m3u8_file = temp_dir / "terabox_stream.m3u8"
            m3u8_file.write_text(first_m3u8, encoding="utf-8")
            mp4_out = out_path.with_suffix(".mp4")
            cmd = [
                FFMPEG_EXE, "-y", "-protocol_whitelist", "file,http,https,tcp,tls,crypto",
                "-i", str(m3u8_file), "-c", "copy", "-movflags", "+faststart", str(mp4_out),
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=600)
            if mp4_out.exists() and mp4_out.stat().st_size > 1024:
                return mp4_out
            return None

        for idx, c_url, sz in init_indexed:
            known[idx] = (idx, c_url, sz)

        max_idx = max(known) if known else -1
        req_count = 1
        no_new_streak = 0
        fail_streak = 0

        while req_count < 320:
            is_complete = bool(known) and min(known) <= 1 and len(known) == (max(known) - min(known) + 1)
            if is_complete and no_new_streak >= max(5, min(10, max_idx + 1)):
                break
            budget = min(320, max(30, (max_idx + 1) * 4)) if max_idx >= 0 else 30
            if req_count >= budget:
                break

            try:
                txt = _query_m3u8(working_quality)
                req_count += 1
                if txt.startswith("#EXTM3U"):
                    fail_streak = 0
                    found_items, _ = _parse_chunks(txt)
                    added = False
                    for idx, c_url, sz in found_items:
                        if idx not in known:
                            known[idx] = (idx, c_url, sz)
                            added = True
                    cur_max = max(known) if known else -1
                    if cur_max > max_idx:
                        max_idx = cur_max
                        no_new_streak = 0
                    elif not added:
                        no_new_streak += 1
                    else:
                        no_new_streak = 0
                else:
                    fail_streak += 1
            except Exception:
                fail_streak += 1
                req_count += 1
            if fail_streak >= 6:
                break
            time.sleep(0.15)

        if not known:
            return None

        chunks = [known[k] for k in sorted(known)]
        seg_dir = temp_dir / "_tb_segs"
        seg_dir.mkdir(parents=True, exist_ok=True)
        total_expected = sum(sz for _, _, sz in chunks)
        done_bytes = 0
        lock = __import__("threading").Lock()

        def _fetch_chunk(item: Tuple[int, str, int]) -> Tuple[int, Path]:
            nonlocal done_bytes
            c_idx, c_url, sz = item
            seg_path = seg_dir / f"chunk_{c_idx:04d}.ts"
            for attempt in range(3):
                try:
                    dl_sess = self._create_cloud_session()
                    r = dl_sess.get(c_url, headers=hdrs, timeout=90)
                    if r.status_code in (200, 206) and r.content:
                        with open(seg_path, "wb") as f:
                            f.write(r.content)
                        with lock:
                            done_bytes += len(r.content)
                            if progress_callback:
                                pct = (done_bytes / total_expected * 95.0) if total_expected > 0 else 0
                                progress_callback({
                                    "percent": pct,
                                    "downloaded": done_bytes,
                                    "total": total_expected,
                                    "speed": 0,
                                    "eta": 0,
                                })
                        return c_idx, seg_path
                except Exception:
                    if attempt < 2:
                        time.sleep(1.0 * (attempt + 1))
            raise DownloaderError(f"Failed downloading TeraBox HLS segment {c_idx}")

        with ThreadPoolExecutor(max_workers=min(4, len(chunks))) as pool:
            seg_results = list(pool.map(_fetch_chunk, chunks))

        concat_txt = seg_dir / "concat.txt"
        with open(concat_txt, "w", encoding="utf-8") as cf:
            for _, sp in sorted(seg_results, key=lambda x: x[0]):
                clean_p = str(sp.resolve()).replace("\\", "/")
                cf.write(f"file '{clean_p}'\n")

        mp4_out = out_path.with_suffix(".mp4")
        proc = subprocess.run(
            [FFMPEG_EXE, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", "-movflags", "+faststart", str(mp4_out)],
            capture_output=True,
            text=True,
            timeout=3600,
        )
        shutil.rmtree(seg_dir, ignore_errors=True)
        if proc.returncode != 0 or not mp4_out.exists() or mp4_out.stat().st_size < 1024:
            logger.warning("TeraBox ffmpeg mux failed (%s): %s", proc.returncode, proc.stderr[-300:])
            return None
        return mp4_out

    def _finalize_cloud_download(
        self,
        out_path: Path,
        temp_dir: Path,
        title: str,
        platform_label: str,
        thumb_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Classify downloaded cloud file (video/photo/audio/document), enforce upload limit, and build result dict."""
        ext = out_path.suffix.lower()
        if ext in VIDEO_EXTS:
            media_type = "video"
        elif ext in AUDIO_EXTS:
            media_type = "audio"
        elif ext in IMAGE_EXTS:
            media_type = "photo"
            sanitized = sanitize_image_file(out_path)
            if sanitized:
                out_path = sanitized
        else:
            media_type = "document"

        duration = self._get_file_duration(out_path) if media_type in ("video", "audio") else 0
        out_path, parts, is_comp, is_split, filesize_mb = self._enforce_size_or_split(
            out_path,
            temp_dir,
            duration=duration,
            media_type=media_type,
            platform_label=platform_label,
        )
        thumb_file = self._extract_video_thumbnail(out_path, temp_dir) if media_type == "video" else None

        return {
            "type": media_type,
            "file_path": out_path,
            "file_paths": parts,
            "dir_path": temp_dir,
            "title": title,
            "uploader": platform_label,
            "duration": duration,
            "thumbnail": thumb_url,
            "thumb_file": thumb_file,
            "is_compressed": is_comp,
            "is_split": is_split,
            "filesize_mb": filesize_mb,
        }

    def _download_terabox(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Smart Multi-Engine TeraBox Downloader supporting all mirror domains:
        1. Canonicalize redirects and extract surl variants.
        2. Direct stateful TeraBox session (/wap/share/filelist + /api/shorturlinfo + /share/list + /share/download).
        3. Dynamic edge worker gateway (terabox.hnn.workers.dev + tbx-proxy / qtcloud fallbacks).
        4. Cookie-less HLS Streaming Pipeline (/share/streaming M3U8_AUTO -> TS chunk concat -> MP4) + high-res thumb image fallback.
        """
        if not requests:
            raise DownloaderError("Requests library not available.")

        chrome_ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        sess = self._create_cloud_session()

        try:
            test_url = url
            if "terabox.com" in test_url and "terabox.app" not in test_url:
                test_url = test_url.replace("terabox.com", "www.terabox.app")
            head_resp = sess.head(test_url, headers={"User-Agent": chrome_ua, "Accept": "*/*"}, allow_redirects=True, timeout=6)
            if head_resp.url and head_resp.url != url:
                url = head_resp.url
        except Exception:
            pass

        surl = extract_terabox_surl(url)
        if not surl:
            raise DownloaderError("Could not extract TeraBox file ID from link.")

        surls_to_try = [surl]
        if surl.startswith("1") and len(surl) > 1:
            surls_to_try.append(surl[1:])
        elif not surl.startswith("1"):
            surls_to_try.append("1" + surl)

        ndus_cookie = self._load_terabox_ndus()
        logger.info("Extracting TeraBox link for surl=%s (has_ndus=%s)...", surl, bool(ndus_cookie))

        headers = {
            "User-Agent": chrome_ua,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://dm.1024tera.com/",
        }
        if ndus_cookie:
            headers["Cookie"] = f"ndus={ndus_cookie}"

        file_info: Optional[Dict[str, Any]] = None
        hls_candidate: Optional[Tuple[str, Dict[str, Any], Dict[str, Any], str]] = None
        tera_hosts = ("dm.1024tera.com", "www.1024terabox.com", "www.terabox.app", "www.1024tera.com")

        # Tier 1: Direct Stateful Session Resolution (/wap/share/filelist + /api/shorturlinfo + /share/list + /share/download)
        tier1_sessions = [sess]
        if cffi_requests and not isinstance(sess, requests.Session):
            tier1_sessions.append(requests.Session())

        active_hls_sess = sess
        for cur_sess in tier1_sessions:
            for web_host in tera_hosts:
                for s in surls_to_try:
                    try:
                        info, items, js_tok, dp_logid, referer = self._terabox_fetch_share_items(
                            cur_sess, web_host, s, headers, ndus_cookie
                        )
                        if not items:
                            continue
                        primary = self._pick_primary_cloud_file(items)
                        if not primary:
                            continue

                        dlink = primary.get("dlink") or ""
                        if not dlink and info and info.get("shareid") and info.get("sign"):
                            try:
                                dl_hdrs = dict(headers)
                                dl_hdrs["Referer"] = referer
                                r_dl = cur_sess.get(
                                    f"https://{web_host}/share/download",
                                    params={
                                        "app_id": "250528",
                                        "web": "1",
                                        "channel": "dubox",
                                        "clienttype": "0",
                                        "jsToken": js_tok,
                                        "dp-logid": dp_logid,
                                        "shareid": info["shareid"],
                                        "uk": info["uk"],
                                        "sign": info["sign"],
                                        "timestamp": info["timestamp"],
                                        "primaryid": info["shareid"],
                                        "product": "share",
                                        "nozip": "0",
                                        "fid_list": f"[{primary['fs_id']}]",
                                    },
                                    headers=dl_hdrs,
                                    timeout=10,
                                )
                                if r_dl.status_code == 200:
                                    dl_json = r_dl.json()
                                    if dl_json.get("errno") == 0 and dl_json.get("dlink"):
                                        dlink = dl_json["dlink"]
                            except Exception:
                                pass

                        fname = primary.get("server_filename") or f"terabox_{s}.mp4"
                        thumb = (primary.get("thumbs") or {}).get("url3") or (primary.get("thumbs") or {}).get("url2")
                        size_b = int(primary.get("size") or 0)

                        if dlink:
                            file_info = {
                                "file_name": fname,
                                "dlink": dlink,
                                "size": size_b,
                                "thumb": thumb,
                            }
                            break

                        # Preserve cookie-less HLS candidate if video/streamable!
                        if info and hls_candidate is None:
                            hls_candidate = (web_host, info, primary, referer)
                            active_hls_sess = cur_sess
                    except Exception as e:
                        logger.debug("Direct TeraBox resolution failed on %s for %s: %s", web_host, s, e)
                if file_info or hls_candidate:
                    break
            if file_info or hls_candidate:
                break

        # Tier 2: Dynamic terabox.hnn.workers.dev gateway (TB.base + TB.workers) + backup workers
        if not file_info:
            tb_cfg = self._get_terabox_worker_config()
            tb_base = tb_cfg.get("base") or ""
            tb_key = tb_cfg.get("key") or ""
            if tb_base:
                try:
                    api_hdrs = {"User-Agent": chrome_ua, "Accept": "application/json"}
                    if tb_key:
                        api_hdrs["Authorization"] = f"Bearer {tb_key}"
                    br = sess.get(
                        f"{tb_base}/api/browse",
                        params={"url": url, "dir": "/", "page": 1, "num": 50},
                        headers=api_hdrs,
                        timeout=10,
                    )
                    if br.status_code == 200:
                        bdata = br.json()
                        files = bdata.get("files") or []
                        # Walk first subdirectory if root only holds directories
                        if not files and bdata.get("dirs"):
                            sub_dir = (bdata["dirs"][0] or {}).get("path")
                            if sub_dir:
                                br2 = sess.get(
                                    f"{tb_base}/api/browse",
                                    params={"url": url, "dir": sub_dir, "page": 1, "num": 50},
                                    headers=api_hdrs,
                                    timeout=10,
                                )
                                if br2.status_code == 200:
                                    files = br2.json().get("files") or []
                        picked = self._pick_primary_cloud_file(files)
                        if picked and picked.get("fs_id"):
                            dr = sess.post(
                                f"{tb_base}/api/download",
                                json={"url": url, "fs_id": picked["fs_id"], "ua": "default"},
                                headers={**api_hdrs, "Content-Type": "application/json"},
                                timeout=14,
                            )
                            if dr.status_code == 200:
                                dj = dr.json()
                                d_url = dj.get("url")
                                if d_url and dj.get("ready") is not False:
                                    # Prefer fast worker proxy if direct CDN rejects, else direct d_url
                                    workers = tb_cfg.get("workers") or []
                                    wkey = tb_cfg.get("wkey") or ""
                                    final_url = d_url
                                    try:
                                        hd = sess.head(d_url, headers={"User-Agent": chrome_ua}, allow_redirects=True, timeout=6)
                                        if hd.status_code >= 400 and workers:
                                            w_base = workers[0].rstrip("/")
                                            final_url = f"{w_base}/?url={quote(d_url, safe='')}" + (f"&key={quote(wkey, safe='')}" if wkey else "")
                                    except Exception:
                                        pass
                                    file_info = {
                                        "file_name": dj.get("filename") or picked.get("server_filename") or f"terabox_{surl}.mp4",
                                        "dlink": final_url,
                                        "size": int(picked.get("size") or 0),
                                        "thumb": None,
                                    }
                except Exception as e:
                    logger.debug("terabox.hnn gateway failed: %s", e)

        # Tier 3: Cloudflare Worker Unified Proxies (tbx-proxy & qtcloud)
        if not file_info:
            proxy_endpoints = []
            for s in surls_to_try:
                proxy_endpoints.append(f"https://tbx-proxy.shakir-ansarii075.workers.dev/?mode=resolve&surl={s}")
                proxy_endpoints.append(f"https://terabox-dl.qtcloud.workers.dev/api/get-info?shorturl={s}")

            for p_url in proxy_endpoints:
                try:
                    r = sess.get(p_url, headers=headers, timeout=10)
                    if r.status_code != 200:
                        continue
                    data = r.json()
                    candidate_items = []
                    if isinstance(data, list):
                        candidate_items = data
                    elif isinstance(data, dict):
                        upstream = data.get("upstream") if isinstance(data.get("upstream"), dict) else data
                        raw_list = upstream.get("list") or data.get("list")
                        if isinstance(raw_list, list) and raw_list:
                            candidate_items = raw_list
                        elif isinstance(data.get("data"), dict):
                            candidate_items = [data["data"]]
                        else:
                            candidate_items = [data]
                    first = self._pick_primary_cloud_file(candidate_items) or (candidate_items[0] if candidate_items else None)
                    if isinstance(first, dict):
                        d = first.get("dlink") or first.get("download_link") or first.get("download_url")
                        if d:
                            file_info = {
                                "file_name": first.get("server_filename") or first.get("file_name") or "terabox_media.mp4",
                                "dlink": d,
                                "size": int(first.get("size") or first.get("size_bytes") or 0),
                                "thumb": (first.get("thumbs") or {}).get("url3") or first.get("thumbnail"),
                            }
                            break
                except Exception as e:
                    logger.debug("Proxy resolution failed for %s: %s", p_url, e)

        # Tier 4: TRUE COOKIE-LESS Streaming HLS Pipeline (/share/streaming M3U8_AUTO -> TS chunks -> MP4)
        if (not file_info or not file_info.get("dlink")) and hls_candidate:
            hls_host, hls_info, hls_file, hls_ref = hls_candidate
            raw_fname = hls_file.get("server_filename") or f"terabox_{surl}.mp4"
            safe_name = re.sub(r'[\\/*?:"<>|]', "", raw_fname).strip() or f"terabox_{surl}.mp4"
            out_target = temp_dir / safe_name

            # If it's an image file (category 3) with a high-res preview URL, fetch directly
            if out_target.suffix.lower() in IMAGE_EXTS:
                thumb_img = (hls_file.get("thumbs") or {}).get("url3")
                if thumb_img:
                    try:
                        dl_headers = {"User-Agent": chrome_ua, "Accept": "*/*", "Referer": hls_ref}
                        self._stream_download_file(thumb_img, out_target, dl_headers, progress_callback=progress_callback, timeout=30)
                        return self._finalize_cloud_download(out_target, temp_dir, safe_name, "TeraBox", thumb_img)
                    except Exception:
                        pass

            # Stream video chunks via cookie-less HLS pipeline
            if str(hls_file.get("category", "")) == "1" or out_target.suffix.lower() in VIDEO_EXTS or not out_target.suffix:
                try:
                    muxed_path = self._download_terabox_hls(
                        active_hls_sess,
                        hls_host,
                        hls_info,
                        hls_file,
                        hls_ref,
                        chrome_ua,
                        out_target,
                        temp_dir,
                        progress_callback=progress_callback,
                    )
                    if muxed_path and muxed_path.exists():
                        thumb_url = (hls_file.get("thumbs") or {}).get("url3")
                        return self._finalize_cloud_download(muxed_path, temp_dir, safe_name, "TeraBox", thumb_url)
                except Exception as e:
                    logger.warning("TeraBox cookie-less HLS fallback failed: %s", e)

        # Tier 5: Direct Legacy Share API fallback (app_id=250528)
        if not file_info:
            for host in ("www.terabox.app", "www.1024tera.com"):
                for s in surls_to_try:
                    try:
                        api_url = f"https://{host}/share/list?app_id=250528&shorturl={s}&root=1"
                        r = sess.get(api_url, headers=headers, timeout=10)
                        if r.status_code == 200:
                            data = r.json()
                            first = self._pick_primary_cloud_file(data.get("list") or [])
                            if first and first.get("dlink"):
                                file_info = {
                                    "file_name": first.get("server_filename") or f"terabox_{s}.mp4",
                                    "dlink": first.get("dlink"),
                                    "size": int(first.get("size", 0)),
                                    "thumb": (first.get("thumbs") or {}).get("url3"),
                                }
                                break
                    except Exception as e:
                        logger.debug("Direct TeraBox API failed on %s for %s: %s", host, s, e)
                if file_info:
                    break

        if not file_info or not file_info.get("dlink"):
            if not ndus_cookie:
                raise DownloaderError(
                    "Unable to extract a downloadable stream for this TeraBox link without an account session cookie (NDUS). "
                    "TeraBox currently blocks direct dlink generation on non-video archives or captcha-gated shares."
                )
            raise DownloaderError(
                "Unable to resolve TeraBox download link. "
                "The session cookie may be expired, or the shared file was removed or is private."
            )

        file_name = file_info["file_name"]
        dlink = file_info["dlink"]
        expected_size = int(file_info.get("size") or 0)

        safe_name = re.sub(r'[\\/*?:"<>|]', "", file_name).strip() or f"terabox_{surl}.mp4"
        out_path = temp_dir / safe_name

        dl_headers = {
            "User-Agent": chrome_ua,
            "Accept": "*/*",
            "Referer": "https://dm.1024tera.com/",
            "Connection": "keep-alive",
        }
        if ndus_cookie:
            dl_headers["Cookie"] = f"ndus={ndus_cookie}"

        logger.info("Downloading TeraBox file '%s'...", safe_name)
        self._stream_download_file(
            dlink,
            out_path,
            dl_headers,
            progress_callback=progress_callback,
            timeout=60,
            expected_size=expected_size,
        )
        return self._finalize_cloud_download(out_path, temp_dir, safe_name, "TeraBox", file_info.get("thumb"))

    @staticmethod
    def _extract_diskwala_meta(file_id: str, chrome_ua: str) -> Tuple[Optional[Dict[str, Any]], bool]:
        """Fetch official metadata from udapi.diskwala.com. Returns (meta_dict, is_not_live)."""
        if not file_id:
            return None, False
        sess = MediaDownloader._create_cloud_session()
        try:
            r = sess.post(
                "https://udapi.diskwala.com/api/v1/file/temp_info",
                json={"id": file_id},
                headers={
                    "User-Agent": chrome_ua,
                    "Accept": "application/json, text/plain, */*",
                    "Content-Type": "application/json",
                    "Origin": "https://diskwala.com",
                    "Referer": f"https://diskwala.com/app/{file_id}",
                },
                timeout=8,
            )
            if r.status_code == 404 or "not live" in (r.text or "").lower():
                return None, True
            if r.status_code == 200:
                j = r.json()
                finfo = j.get("fileInfo") or {}
                upl = j.get("uploader") or {}
                if finfo:
                    return {
                        "name": finfo.get("name"),
                        "size": int(finfo.get("size") or 0),
                        "extension": (finfo.get("extension") or "").lstrip("."),
                        "mime": finfo.get("type") or "",
                        "thumb": upl.get("p_p") or finfo.get("thumbnail"),
                    }, False
        except Exception as e:
            logger.debug("udapi.diskwala.com metadata check failed: %s", e)

        # Fallback metadata from diskwala-videodownloader.com cache/oracle
        try:
            r2 = sess.get(f"https://diskwala-videodownloader.com/api/resolve/{file_id}", timeout=8)
            if r2.status_code == 200:
                j2 = r2.json()
                return {
                    "name": j2.get("title"),
                    "size": int(j2.get("size") or 0),
                    "extension": (j2.get("extension") or "").lstrip("."),
                    "mime": j2.get("mime") or "",
                    "thumb": j2.get("thumbnail"),
                    "stream_url": j2.get("stream_url"),
                    "download_url": j2.get("download_url"),
                }, False
        except Exception:
            pass
        return None, False

    @staticmethod
    def _extract_dl_from_diskwala_payload(data: Any) -> str:
        """Extract download/stream URL from heterogeneous DiskWala JSON schemas."""
        if not isinstance(data, dict):
            return ""
        url_keys = (
            "download_url", "downloadUrl", "video_url", "videoUrl",
            "stream_url", "streamUrl", "direct_url", "directUrl",
            "watchUrl", "url", "dlink",
        )
        for container in (data, data.get("fileInfo"), data.get("data"), data.get("result")):
            if isinstance(container, dict):
                for k in url_keys:
                    val = container.get(k)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
        return ""

    def _download_diskwala(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Smart Multi-Tier DiskWala Downloader (diskwala.com, diskwala.fun):
        1. Canonicalize /c/<code> & /app/<id> links and query official udapi.diskwala.com metadata + liveness check.
        2. Configured private resolver (DISKWALA_API_URL / DISKWALA_PROXY_URL + DISKWALA_API_KEY) with fileInfo schema support.
        3. Public gateways (diskwala-videodownloader, thediskwala, playdiskwala, diskwala.fun) with relative /api/stream resolution.
        4. Direct page HTML / HLS (.m3u8) / S3 CDN extraction.
        """
        if not requests:
            raise DownloaderError("Requests library not available.")

        chrome_ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        sess = self._create_cloud_session()

        file_id = extract_diskwala_id(url)
        canonical_url = f"https://www.diskwala.com/app/{file_id}" if (file_id and "/app/" in url) else url
        logger.info("Extracting DiskWala file for id='%s' (url=%s)...", file_id, url)

        headers = {
            "User-Agent": chrome_ua,
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://diskwala.com/",
            "Origin": "https://diskwala.com",
        }

        # Pre-flight metadata & 404 dead-link guard
        meta, is_not_live = self._extract_diskwala_meta(file_id, chrome_ua)
        if is_not_live:
            raise DownloaderError("This DiskWala file does not exist or has been removed.")

        file_info: Optional[Dict[str, Any]] = None

        # Pre-populate from resolver cache if it already contains stream/download URL
        if meta and (meta.get("download_url") or meta.get("stream_url")):
            d_prefill = meta.get("download_url") or meta.get("stream_url")
            file_info = {
                "file_name": meta.get("name") or f"diskwala_{file_id}.mp4",
                "dlink": d_prefill,
                "size": meta.get("size") or 0,
                "thumb": meta.get("thumb"),
                "ext": meta.get("extension") or "",
            }

        # Tier 1: Configured Custom API (DISKWALA_API_URL / DISKWALA_PROXY_URL + DISKWALA_API_KEY)
        api_url = (
            getattr(config, "DISKWALA_API_URL", "").strip()
            or os.getenv("DISKWALA_PROXY_URL", "").strip()
        )
        api_key = getattr(config, "DISKWALA_API_KEY", "").strip()
        if not file_info and api_url:
            try:
                custom_headers = dict(headers)
                if api_key:
                    custom_headers["x-api-key"] = api_key
                    custom_headers["Authorization"] = f"Bearer {api_key}"
                r = sess.post(api_url, json={"url": canonical_url, "id": file_id}, headers=custom_headers, timeout=25)
                if r.status_code in (404, 405):
                    r = sess.get(api_url, params={"url": canonical_url, "id": file_id}, headers=custom_headers, timeout=25)
                if r.status_code == 200:
                    data = r.json()
                    dl = self._extract_dl_from_diskwala_payload(data)
                    if dl:
                        f_node = data.get("fileInfo") if isinstance(data.get("fileInfo"), dict) else data
                        file_info = {
                            "file_name": f_node.get("name") or f_node.get("file_name") or data.get("title") or (meta or {}).get("name") or f"diskwala_{file_id}.mp4",
                            "dlink": dl,
                            "size": int(f_node.get("size") or data.get("file_size") or (meta or {}).get("size") or 0),
                            "thumb": data.get("thumbnail") or data.get("thumb") or (meta or {}).get("thumb"),
                            "ext": (f_node.get("extension") or (meta or {}).get("extension") or "").lstrip("."),
                        }
            except Exception as e:
                logger.debug("Custom DiskWala API failed: %s", e)

        # Tier 2: Public Gateways (diskwala-videodownloader, thediskwala, playdiskwala)
        if not file_info:
            encoded_url = quote(canonical_url, safe="")
            endpoints = [
                f"https://thediskwala.com/api/diskwala-free?url={encoded_url}",
                f"https://thediskwala.com/api/diskwala?url={encoded_url}",
                f"https://playdiskwala.in/api/diskwala-free?url={encoded_url}",
                f"https://playdiskwala.in/api/diskwala?url={encoded_url}",
            ]
            if file_id:
                endpoints.insert(0, f"https://diskwala-videodownloader.com/api/download/{file_id}")
                endpoints.insert(1, f"https://diskwala-videodownloader.com/api/stream/{file_id}")

            for ep in endpoints:
                parsed_ep = urlparse(ep)
                ep_origin = f"{parsed_ep.scheme}://{parsed_ep.netloc}"
                try:
                    r = sess.get(
                        ep,
                        headers={
                            "User-Agent": chrome_ua,
                            "Referer": ep_origin + "/",
                            "Accept": "application/json, text/plain, */*",
                        },
                        timeout=8,
                    )
                    if r.status_code == 200:
                        data = r.json()
                        dl = self._extract_dl_from_diskwala_payload(data)
                        if dl:
                            if dl.startswith("/"):
                                dl = urljoin(ep_origin, dl)
                                if "/api/stream" in dl and "download=" not in dl:
                                    dl += ("&" if "?" in dl else "?") + "download=1"
                            file_info = {
                                "file_name": data.get("title") or data.get("file_name") or (meta or {}).get("name") or f"diskwala_{file_id}.mp4",
                                "dlink": dl,
                                "size": int(data.get("size") or data.get("file_size") or (meta or {}).get("size") or 0),
                                "thumb": data.get("thumbnail") or data.get("thumb") or (meta or {}).get("thumb"),
                                "ext": (meta or {}).get("extension") or "",
                            }
                            break
                except Exception as e:
                    logger.debug("Public DiskWala gateway %s failed: %s", ep, e)

        # Tier 3: Upstream Multi-Platform Resolver (diskwala.fun/api/resolve)
        if not file_info:
            try:
                fun_resp = sess.post(
                    "https://diskwala.fun/api/resolve",
                    json={"url": canonical_url},
                    headers={
                        "Content-Type": "application/json",
                        "User-Agent": chrome_ua,
                        "Referer": "https://diskwala.fun/",
                        "Origin": "https://diskwala.fun",
                        "Accept": "application/json",
                    },
                    timeout=8,
                )
                if fun_resp.status_code == 200:
                    data = fun_resp.json()
                    dl = self._extract_dl_from_diskwala_payload(data)
                    res = data.get("result") or data.get("data") or {}
                    if dl:
                        file_info = {
                            "file_name": res.get("title") or res.get("fileName") or (meta or {}).get("name") or f"diskwala_{file_id}.mp4",
                            "dlink": dl,
                            "size": int(res.get("size") or res.get("fileSize") or (meta or {}).get("size") or 0),
                            "thumb": res.get("thumbnail") or res.get("thumb") or (meta or {}).get("thumb"),
                            "ext": (meta or {}).get("extension") or "",
                        }
            except Exception as e:
                logger.debug("DiskWala fun resolver failed: %s", e)

        # Tier 4: Direct Webpage HTML / CDN / HLS Scraping
        if not file_info:
            candidate_urls = [canonical_url]
            if file_id:
                candidate_urls.extend([
                    f"https://www.diskwala.com/app/{file_id}",
                    f"https://diskwala.fun/s/{file_id}",
                ])
            for c_url in candidate_urls:
                try:
                    r = sess.get(c_url, headers=headers, timeout=8, allow_redirects=True)
                    if r.status_code != 200:
                        continue
                    html_text = r.text
                    v_match = (
                        re.search(r'property="og:video(?::secure_url)?"\s+content="([^"]+)"', html_text, re.I)
                        or re.search(r'content="([^"]+)"\s+property="og:video(?::secure_url)?"', html_text, re.I)
                        or re.search(r'(?:source\s+src|video\s+src)="([^"]+)"', html_text, re.I)
                        or re.search(r'(https?://[^\s"\'<>]+\.(?:m3u8|mp4|mkv)(?:\?[^\s"\'<>]*)?)', html_text, re.I)
                    )
                    if v_match:
                        title_m = re.search(r'property="og:title"\s+content="([^"]+)"', html_text, re.I)
                        title = (title_m.group(1).strip() if title_m else "") or (meta or {}).get("name") or f"diskwala_{file_id}.mp4"
                        file_info = {
                            "file_name": title,
                            "dlink": v_match.group(1),
                            "size": (meta or {}).get("size") or 0,
                            "thumb": (meta or {}).get("thumb"),
                            "ext": (meta or {}).get("extension") or "",
                        }
                        break
                except Exception:
                    pass

        if not file_info or not file_info.get("dlink"):
            meta_hint = ""
            if meta and meta.get("name"):
                mb_sz = (meta.get("size") or 0) / (1024 * 1024)
                meta_hint = f" Found file '{meta['name']}' ({mb_sz:.1f} MB), but"
            else:
                meta_hint = " DiskWala"
            raise DownloaderError(
                f"Unable to download DiskWala link.{meta_hint} upstream media streams are protected by AppiCrypt DRM verification. "
                "DiskWala links are protected until public gateways or a private resolver API are active."
            )

        file_name = file_info["file_name"]
        dlink = file_info["dlink"]
        expected_size = int(file_info.get("size") or 0)
        known_ext = (file_info.get("ext") or "").strip().lstrip(".")

        safe_name = re.sub(r'[\\/*?:"<>|]', "", file_name).strip() or f"diskwala_{file_id}.mp4"
        if not Path(safe_name).suffix:
            safe_name += f".{known_ext}" if known_ext else ".mp4"
        out_path = temp_dir / safe_name

        dl_headers = {
            "User-Agent": chrome_ua,
            "Accept": "*/*",
            "Referer": "https://diskwala.com/",
            "Connection": "keep-alive",
        }

        logger.info("Downloading DiskWala file '%s'...", safe_name)
        parsed_dl = urlparse(dlink)
        if ".m3u8" in parsed_dl.path.lower() or ".m3u8" in parsed_dl.query.lower():
            mp4_out = out_path.with_suffix(".mp4")
            subprocess.run(
                [FFMPEG_EXE, "-y", "-headers", "Referer: https://diskwala.com/\r\n", "-i", dlink, "-c", "copy", "-movflags", "+faststart", str(mp4_out)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=3600,
            )
            out_path = mp4_out
        else:
            self._stream_download_file(
                dlink,
                out_path,
                dl_headers,
                progress_callback=progress_callback,
                timeout=60,
                expected_size=expected_size,
            )

        return self._finalize_cloud_download(out_path, temp_dir, safe_name, "DiskWala", file_info.get("thumb"))

    def _download_tiktok(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Download TikTok media using high-speed watermark-free direct API (TikWM)
        with regional ISP bypass (essential for regions where tiktok.com is blocked).
        Supports:
        - Clean watermark-free HD videos
        - Photo slide/carousel albums
        - Video title, creator, cover art, and duration
        """
        if not requests:
            return None

        logger.info(f"Extracting TikTok media for {url} via direct bypass API...")
        api_url = "https://www.tikwm.com/api/"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
        }

        try:
            resp = requests.post(
                api_url,
                data={"url": url, "hd": 1},
                headers=headers,
                timeout=15,
            )
            if resp.status_code != 200:
                logger.warning(f"TikWM API status {resp.status_code}")
                return None

            data = resp.json()
            if data.get("code") != 0 or not data.get("data"):
                logger.warning(f"TikWM API error: {data.get('msg')}")
                return None

            tt_data = data["data"]
            vid_id = str(tt_data.get("id") or int(time.time()))
            title = tt_data.get("title") or "TikTok Media"
            author = (tt_data.get("author") or {}).get("nickname") or (tt_data.get("author") or {}).get("unique_id") or "TikTok"
            duration = int(tt_data.get("duration") or 0)
            cover_url = tt_data.get("cover")

            # 1. Download Cover Art if available
            thumb_file = None
            if cover_url:
                try:
                    c_resp = requests.get(cover_url, headers=headers, timeout=10)
                    if c_resp.status_code == 200:
                        t_path = temp_dir / f"tiktok_thumb_{vid_id}.jpg"
                        with open(t_path, "wb") as f:
                            f.write(c_resp.content)
                        thumb_file = t_path
                except Exception:
                    thumb_file = None

            # 2. Check for Photo Carousel / Slide Images
            images = tt_data.get("images") or []
            if images:
                def _dl_tt_slide(item):
                    idx, img_url = item
                    try:
                        i_resp = requests.get(img_url, headers=headers, timeout=15)
                        if i_resp.status_code == 200 and i_resp.content:
                            i_path = temp_dir / f"tiktok_{vid_id}_{idx+1}.jpg"
                            i_path.write_bytes(i_resp.content)
                            return idx, (sanitize_image_file(i_path) or i_path)
                    except Exception as e:
                        logger.debug(f"Failed to download TikTok slide image {idx}: {e}")
                    return idx, None

                img_paths: List[Path] = []
                with ThreadPoolExecutor(max_workers=min(len(images), 5)) as pool:
                    results = sorted(pool.map(_dl_tt_slide, enumerate(images[:50])), key=lambda x: x[0])
                    img_paths = [p for _, p in results if p]

                if img_paths:
                    return {
                        "type": "album" if len(img_paths) > 1 else "photo",
                        "file_paths": img_paths,
                        "file_path": img_paths[0],
                        "dir_path": temp_dir,
                        "title": title,
                        "uploader": author,
                        "duration": 0,
                        "thumbnail": cover_url,
                        "thumb_file": thumb_file,
                        "filesize_mb": sum(p.stat().st_size for p in img_paths) / (1024 * 1024),
                    }

            # 3. Video Download (HD preferred, fallback to standard non-watermarked)
            video_url = tt_data.get("hdplay") or tt_data.get("play")
            if not video_url:
                return None

            video_path = temp_dir / f"tiktok_{vid_id}.mp4"
            expected_tt = int(tt_data.get("hd_size") or tt_data.get("size") or 0)
            self._stream_download_file(
                video_url,
                video_path,
                headers,
                progress_callback=progress_callback,
                timeout=45,
                expected_size=expected_tt,
            )

            video_path, parts, is_comp, is_split, filesize_mb = self._enforce_size_or_split(
                video_path,
                temp_dir,
                duration=duration,
                media_type="video",
                platform_label="TikTok",
            )

            if not thumb_file:
                thumb_file = self._extract_video_thumbnail(video_path, temp_dir)

            return {
                "type": "video",
                "file_path": video_path,
                "file_paths": parts,
                "dir_path": temp_dir,
                "title": title,
                "uploader": author,
                "duration": duration,
                "thumbnail": cover_url,
                "thumb_file": thumb_file,
                "filesize_mb": filesize_mb,
                "is_compressed": is_comp,
                "is_split": is_split,
            }

        except Exception as e:
            logger.warning(f"TikTok direct extractor exception: {e}")
            return None

    def _download_tiktok_audio(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Direct audio extraction for TikTok via TikWM API."""
        if not requests:
            return None

        try:
            api_url = "https://www.tikwm.com/api/"
            headers = {"User-Agent": "Mozilla/5.0"}
            resp = requests.post(api_url, data={"url": url}, headers=headers, timeout=12)
            if resp.status_code != 200:
                return None
            data = resp.json()
            if data.get("code") != 0 or not data.get("data"):
                return None

            tt_data = data["data"]
            vid_id = str(tt_data.get("id") or int(time.time()))
            title = tt_data.get("title") or "TikTok Audio"
            author = (tt_data.get("author") or {}).get("nickname") or "TikTok"
            music_url = tt_data.get("music") or tt_data.get("play")
            if not music_url:
                return None

            # Download audio stream
            raw_audio_path = temp_dir / f"tiktok_{vid_id}.raw"
            r = requests.get(music_url, headers=headers, stream=True, timeout=20)
            if r.status_code != 200:
                return None

            with open(raw_audio_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=32768):
                    if chunk:
                        f.write(chunk)

            # Download thumbnail for album art
            thumb_file = None
            cover_url = tt_data.get("cover")
            if cover_url:
                try:
                    c_resp = requests.get(cover_url, headers=headers, timeout=8)
                    if c_resp.status_code == 200:
                        thumb_file = temp_dir / f"tiktok_cover_{vid_id}.jpg"
                        with open(thumb_file, "wb") as f:
                            f.write(c_resp.content)
                except Exception:
                    thumb_file = None

            # Convert to standard 192k MP3 using FFmpeg
            clean_title = re.sub(r'[\\/*?:"<>|]', "", title)[:40].strip() or "TikTok_Audio"
            mp3_path = temp_dir / f"{clean_title}.mp3"
            cmd = [
                FFMPEG_EXE,
                "-y",
                "-i", str(raw_audio_path),
                "-vn",
                "-acodec", "libmp3lame",
                "-b:a", "192k",
                str(mp3_path),
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=30)
            try:
                raw_audio_path.unlink()
            except Exception:
                pass

            filesize_mb = mp3_path.stat().st_size / (1024 * 1024)
            return {
                "file_path": mp3_path,
                "thumb_file": thumb_file,
                "dir_path": temp_dir,
                "title": title,
                "uploader": author,
                "duration": int(tt_data.get("duration") or 0),
                "filesize_mb": filesize_mb,
            }
        except Exception as e:
            logger.warning(f"TikTok audio direct conversion failed: {e}")
            return None

    def _get_instagram_metadata(self, shortcode: str) -> Dict[str, Any]:
        """
        Extract authentic caption, author username, and duration from Instagram logged-out embed context.
        """
        result = {
            "title": "Instagram Post",
            "uploader": "Instagram",
            "duration": 0,
        }
        if not requests:
            return result

        candidates = [
            f"https://www.instagram.com/reel/{shortcode}/embed/captioned/",
            f"https://www.instagram.com/p/{shortcode}/embed/captioned/",
        ]
        bot_headers = {
            "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        for emb_url in candidates:
            try:
                r = requests.get(emb_url, headers=bot_headers, timeout=8, allow_redirects=False)
                if r.status_code == 200 and r.text:
                    html_text = r.text
                    idx = html_text.find('"contextJSON":')
                    if idx != -1:
                        decoder = json.JSONDecoder()
                        raw_str, _ = decoder.raw_decode(html_text[idx + len('"contextJSON":'):])
                        if raw_str:
                            ctx_obj = json.loads(raw_str)
                            gql_media = (ctx_obj.get("gql_data") or {}).get("shortcode_media") or {}
                            edges = (gql_media.get("edge_media_to_caption") or {}).get("edges") or []
                            if edges and edges[0].get("node", {}).get("text"):
                                result["title"] = edges[0]["node"]["text"].strip()
                            owner = gql_media.get("owner") or {}
                            if owner.get("username"):
                                result["uploader"] = owner["username"]
                            if gql_media.get("video_duration"):
                                result["duration"] = int(gql_media["video_duration"])
                            return result

                    if BeautifulSoup:
                        soup = BeautifulSoup(html_text, "html.parser")
                        og_desc = soup.find("meta", property="og:description")
                        og_title = soup.find("meta", property="og:title")
                        if og_desc and og_desc.get("content"):
                            result["title"] = og_desc["content"].strip()
                        if og_title and og_title.get("content"):
                            t_val = og_title["content"].strip()
                            if "@" in t_val:
                                result["uploader"] = t_val.split("@")[-1].split(")")[0].strip()
                        if result["title"] != "Instagram Post":
                            return result
            except Exception as e:
                logger.debug("Instagram embed metadata extraction failed for %s: %s", shortcode, e)

        return result

    def _download_instagram_saveinsta(
        self,
        canonical_url: str,
        shortcode: str,
        temp_dir: Path,
        meta_info: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Download Instagram reel, video, photo, or multi-item carousel album using SaveInsta / Snapinsta API
        with Chrome TLS impersonation and JWT token decoding directly to Meta CDN endpoints.
        """
        client = cffi_requests if cffi_requests else requests
        if not client:
            return None
        cffi_kw = {"impersonate": "chrome124"} if cffi_requests else {}

        ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        )

        for site_base, path_suffix in (
            ("https://saveinsta.to", "/en"),
            ("https://snapinsta.to", "/en"),
        ):
            try:
                headers = {"User-Agent": ua, "Referer": site_base + path_suffix}
                h_res = client.get(site_base + path_suffix, headers=headers, timeout=10, **cffi_kw)
                if h_res.status_code != 200:
                    continue
                k_exp_m = re.search(r'k_exp\s*=\s*["\']([^"\']+)["\']', h_res.text)
                k_token_m = re.search(r'k_token\s*=\s*["\']([^"\']+)["\']', h_res.text)
                if not k_exp_m or not k_token_m:
                    continue
                k_exp = k_exp_m.group(1)
                k_token = k_token_m.group(1)

                ajax_hdrs = {**headers, "X-Requested-With": "XMLHttpRequest", "Origin": site_base}
                v_res = client.post(
                    f"{site_base}/api/userverify",
                    data={"url": canonical_url},
                    headers=ajax_hdrs,
                    timeout=10,
                    **cffi_kw,
                )
                cftoken = (v_res.json() if v_res.status_code == 200 else {}).get("token")
                if not cftoken:
                    continue

                s_data = {
                    "q": canonical_url,
                    "t": "media",
                    "lang": "en",
                    "v": "v2",
                    "k_exp": k_exp,
                    "k_token": k_token,
                    "cftoken": cftoken,
                }
                s_res = client.post(
                    f"{site_base}/api/ajaxSearch",
                    data=s_data,
                    headers=ajax_hdrs,
                    timeout=18,
                    **cffi_kw,
                )
                if s_res.status_code != 200:
                    continue
                s_json = s_res.json()
                if s_json.get("status") != "ok":
                    continue
                d_html = s_json.get("data", "")
                if not d_html:
                    continue

                li_items = re.findall(r'<li\b[^>]*>([\s\S]*?)</li>', d_html) or [d_html]
                tasks = []

                for idx, li_block in enumerate(li_items[:50]):
                    btn_matches = re.findall(
                        r'href=["\'](https://dl\.snapcdn\.app/saveinsta\?token=[^\s"\'<>]+)["\']',
                        li_block,
                    )
                    if not btn_matches:
                        continue

                    best_url = None
                    is_vid = False
                    for b_url in btn_matches:
                        t_val = urllib.parse.parse_qs(urllib.parse.urlparse(b_url).query).get("token", [""])[0]
                        if t_val:
                            try:
                                payload = t_val.split(".")[1]
                                padded = payload + "=" * (-len(payload) % 4)
                                d = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
                                direct = d.get("url", "")
                                if ".mp4" in direct or "video" in direct:
                                    best_url = direct
                                    is_vid = True
                                    break
                            except Exception:
                                pass

                    if not best_url:
                        first_b = btn_matches[0]
                        t_val = urllib.parse.parse_qs(urllib.parse.urlparse(first_b).query).get("token", [""])[0]
                        if t_val:
                            try:
                                payload = t_val.split(".")[1]
                                padded = payload + "=" * (-len(payload) % 4)
                                d = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
                                best_url = d.get("url") or first_b
                            except Exception:
                                best_url = first_b
                        else:
                            best_url = first_b
                        is_vid = False

                    if best_url:
                        ext = ".mp4" if is_vid else ".jpg"
                        dest_path = temp_dir / f"ig_si_{shortcode}_{idx}{ext}"
                        tasks.append((idx, best_url, is_vid, dest_path))

                if not tasks:
                    continue

                downloaded_files: List[Path] = []
                ua_header = {"User-Agent": ua}

                def _dl_single_task(task_item):
                    i_idx, b_url, is_v, d_path = task_item
                    try:
                        dl_resp = (requests.get if requests else client.get)(
                            b_url, headers=ua_header, stream=True, timeout=30
                        )
                        if dl_resp.status_code == 200:
                            with open(d_path, "wb") as f:
                                for chunk in dl_resp.iter_content(STREAM_CHUNK_SIZE):
                                    f.write(chunk)
                            if is_v:
                                return (i_idx, d_path)
                            val_img = sanitize_image_file(d_path)
                            if val_img:
                                return (i_idx, val_img)
                    except Exception as dle:
                        logger.debug("SaveInsta download task %s error: %s", i_idx, dle)
                    return (i_idx, None)

                if len(tasks) == 1:
                    _, res_f = _dl_single_task(tasks[0])
                    if res_f:
                        downloaded_files.append(res_f)
                else:
                    with ThreadPoolExecutor(max_workers=min(len(tasks), 5)) as pool:
                        res_items = list(pool.map(_dl_single_task, tasks))
                        res_items.sort(key=lambda x: x[0])
                        for _, res_f in res_items:
                            if res_f:
                                downloaded_files.append(res_f)

                if downloaded_files:
                    title = meta_info.get("title") or "Instagram Post"
                    author = meta_info.get("uploader") or "Instagram"
                    duration = meta_info.get("duration", 0)
                    return self._package_media_files(downloaded_files, temp_dir, title, author, duration=duration)
            except Exception as e:
                logger.debug("%s extraction failed for %s: %s", site_base, shortcode, e)
                continue

        return None

    def _download_instagram_cobalt(
        self,
        canonical_url: str,
        shortcode: str,
        temp_dir: Path,
        meta_info: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        """
        Download Instagram media using public Cobalt instances.
        """
        if not requests:
            return None

        instances = [
            "https://cobaltapi.cjs.nz/",
        ]

        title = meta_info.get("title") or "Instagram Post"
        author = meta_info.get("uploader") or "Instagram"
        duration = meta_info.get("duration", 0)

        for inst in instances:
            try:
                c_resp = requests.post(
                    inst,
                    json={"url": canonical_url},
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "User-Agent": "UniversalMediaDownloader/1.0",
                    },
                    timeout=15,
                )
                if c_resp.status_code != 200:
                    continue
                c_data = c_resp.json()
                status = c_data.get("status")

                if status in ("redirect", "tunnel") and c_data.get("url"):
                    media_url = c_data["url"]
                    fn = c_data.get("filename", "")
                    is_vid = fn.endswith(".mp4") or "reel" in canonical_url or "/tv/" in canonical_url
                    ext = ".mp4" if is_vid else ".jpg"
                    dest = temp_dir / f"ig_cobalt_{shortcode}{ext}"
                    dl = requests.get(media_url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=30)
                    if dl.status_code == 200:
                        with open(dest, "wb") as f:
                            for chunk in dl.iter_content(STREAM_CHUNK_SIZE):
                                f.write(chunk)
                        if is_vid:
                            mb = dest.stat().st_size / (1024 * 1024)
                            thumb_file = self._extract_video_thumbnail(dest, temp_dir)
                            return {
                                "type": "video",
                                "file_path": dest,
                                "file_paths": [dest],
                                "dir_path": temp_dir,
                                "title": title,
                                "uploader": author,
                                "duration": duration,
                                "thumbnail": None,
                                "thumb_file": thumb_file,
                                "filesize_mb": mb,
                            }
                        else:
                            val_img = sanitize_image_file(dest) or dest
                            mb = val_img.stat().st_size / (1024 * 1024)
                            return {
                                "type": "photo",
                                "file_path": val_img,
                                "file_paths": [val_img],
                                "dir_path": temp_dir,
                                "title": title,
                                "uploader": author,
                                "duration": 0,
                                "thumbnail": None,
                                "filesize_mb": mb,
                            }
                elif status == "picker" and c_data.get("picker"):
                    picker_items = c_data["picker"]
                    picker_tasks = []
                    for idx, item in enumerate(picker_items[:50]):
                        p_url = item.get("url")
                        if not p_url:
                            continue
                        p_type = item.get("type", "photo")
                        is_vid = (p_type == "video")
                        ext = ".mp4" if is_vid else ".jpg"
                        dest = temp_dir / f"ig_cobalt_picker_{shortcode}_{idx}{ext}"
                        picker_tasks.append((idx, p_url, is_vid, dest))

                    downloaded_files: List[Path] = []

                    def _dl_cobalt_item(task_item):
                        i_idx, p_url, is_v, d_path = task_item
                        try:
                            dl = requests.get(p_url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=30)
                            if dl.status_code == 200:
                                with open(d_path, "wb") as f:
                                    for chunk in dl.iter_content(STREAM_CHUNK_SIZE):
                                        f.write(chunk)
                                if is_v:
                                    return (i_idx, d_path)
                                else:
                                    val_img = sanitize_image_file(d_path)
                                    if val_img:
                                        return (i_idx, val_img)
                        except Exception as ce:
                            logger.debug("Cobalt item %s error: %s", i_idx, ce)
                        return (i_idx, None)

                    if len(picker_tasks) == 1:
                        _, res_f = _dl_cobalt_item(picker_tasks[0])
                        if res_f:
                            downloaded_files.append(res_f)
                    elif len(picker_tasks) > 1:
                        with ThreadPoolExecutor(max_workers=min(len(picker_tasks), 5)) as pool:
                            c_items = list(pool.map(_dl_cobalt_item, picker_tasks))
                            c_items.sort(key=lambda x: x[0])
                            for _, res_f in c_items:
                                if res_f:
                                    downloaded_files.append(res_f)

                    if downloaded_files:
                        return self._package_media_files(downloaded_files, temp_dir, title, author, duration=duration)
            except Exception as e:
                logger.debug("Cobalt instance %s failed for %s: %s", inst, shortcode, e)
                continue

        return None

    def _download_instagram(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """
        Download Instagram posts (single photos, multi-image carousels, mixed albums, or reels)
        using multi-strategy extraction:
        1. SaveInsta engine (works seamlessly without cookies for reels, posts, albums)
        2. Cobalt engine (direct high-speed CDN resolver)
        3. Instaloader engine (with session cookies if available)
        4. gallery-dl engine (with canonical URL and session cookies if available)
        5. yt-dlp with TLS browser impersonation
        6. Logged-out GraphQL Polaris query with live LSD token & session cookies
        7. Embed page & OpenGraph meta tag extractor (with mirror fallbacks)
        8. Instagram public oEmbed API
        """
        if not requests:
            return None

        shortcode = extract_instagram_shortcode(url)
        if not shortcode:
            return None

        canonical_url = f"https://www.instagram.com/p/{shortcode}/"

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        meta_info = self._get_instagram_metadata(shortcode)

        # Strategy 1: SaveInsta Engine (works without cookies across reels, photos, carousels)
        try:
            si_res = self._download_instagram_saveinsta(canonical_url, shortcode, temp_dir, meta_info)
            if si_res:
                return si_res
        except Exception as e:
            logger.debug("SaveInsta extraction failed for %s: %s", shortcode, e)

        # Strategy 2: Cobalt Engine (direct high-speed CDN resolver)
        try:
            cobalt_res = self._download_instagram_cobalt(canonical_url, shortcode, temp_dir, meta_info)
            if cobalt_res:
                return cobalt_res
        except Exception as e:
            logger.debug("Cobalt instagram extraction failed for %s: %s", shortcode, e)

        # Strategy 3: Instaloader Engine (handles photos, multi-image carousels, videos, reels)
        if instaloader:
            try:
                L = instaloader.Instaloader(
                    download_pictures=True,
                    download_videos=True,
                    download_video_thumbnails=False,
                    save_metadata=False,
                    compress_json=False,
                    post_metadata_txt_pattern="",
                    max_connection_attempts=2,
                    dirname_pattern=str(temp_dir),
                )
                if getattr(config, "COOKIES_FILE", None) and self._is_valid_cookie_file(config.COOKIES_FILE):
                    try:
                        cj = http.cookiejar.MozillaCookieJar(str(config.COOKIES_FILE))
                        cj.load(ignore_discard=True, ignore_expires=True)
                        for cookie in cj:
                            if "instagram.com" in (cookie.domain or ""):
                                L.context._session.cookies.set_cookie(cookie)
                    except Exception as ce:
                        logger.debug("Failed to inject cookies into Instaloader: %s", ce)

                post = instaloader.Post.from_shortcode(L.context, shortcode)
                caption = post.caption or "Instagram Post"
                author = post.owner_username or "Instagram"

                L.download_post(post, target="media")

                all_files = sorted([f for f in temp_dir.rglob("*") if f.is_file()], key=lambda f: f.name)
                media_files: List[Path] = []
                for f in all_files:
                    if f.suffix.lower() in VIDEO_EXTS:
                        media_files.append(f)
                    elif f.suffix.lower() in IMAGE_EXTS:
                        valid_img = sanitize_image_file(f)
                        if valid_img:
                            media_files.append(valid_img)

                if media_files:
                    return self._package_media_files(media_files, temp_dir, caption, author)
            except Exception as e:
                logger.debug("Instaloader extraction failed for %s: %s", shortcode, e)

        # Strategy 4: gallery-dl engine with canonical clean URL
        try:
            gdl_res = self._download_gallery_dl(canonical_url, temp_dir)
            if gdl_res:
                return gdl_res
        except Exception as e:
            logger.debug("gallery-dl instagram extraction failed for %s: %s", shortcode, e)

        # Strategy 5: yt-dlp with TLS browser impersonation
        try:
            ydl_opts = self._get_ydl_base_opts(use_cookies=True, use_impersonate=True, target_url=canonical_url)
            ydl_opts.update({
                "paths": {"home": temp_dir.as_posix()},
                "outtmpl": {"default": "%(id).30s.%(ext)s"},
                "format": "best",
            })
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(canonical_url, download=True)
            files = [f for f in temp_dir.glob("*") if f.is_file()]
            vid_files = [f for f in files if f.suffix.lower() in VIDEO_EXTS]
            img_files = [f for f in files if f.suffix.lower() in IMAGE_EXTS]
            if vid_files:
                target = vid_files[0]
                mb = target.stat().st_size / (1024 * 1024)
                thumb_file = self._extract_video_thumbnail(target, temp_dir)
                return {
                    "type": "video",
                    "file_path": target,
                    "file_paths": [target],
                    "dir_path": temp_dir,
                    "title": (info or {}).get("title") or "Instagram Video",
                    "uploader": (info or {}).get("uploader") or "Instagram",
                    "duration": int((info or {}).get("duration") or 0),
                    "thumbnail": (info or {}).get("thumbnail"),
                    "thumb_file": thumb_file,
                    "filesize_mb": mb,
                }
            elif img_files:
                target = img_files[0]
                valid_img = sanitize_image_file(target)
                if valid_img:
                    mb = valid_img.stat().st_size / (1024 * 1024)
                    return {
                        "type": "photo",
                        "file_path": valid_img,
                        "file_paths": [valid_img],
                        "dir_path": temp_dir,
                        "title": (info or {}).get("title") or "Instagram Photo",
                        "uploader": (info or {}).get("uploader") or "Instagram",
                        "duration": 0,
                        "thumbnail": None,
                        "filesize_mb": mb,
                    }
        except Exception as e:
            logger.debug("yt-dlp instagram direct extraction failed for %s: %s", shortcode, e)

        # Strategy 4: Logged-out GraphQL Polaris query with live LSD token & session cookies
        try:
            sess = requests.Session()
            sess.headers.update(headers)
            r_init = sess.get("https://www.instagram.com/", timeout=8)
            lsd_match = (
                re.search(r'\["LSD",\[\],\{"token":"([^"]+)"', r_init.text)
                or re.search(r'"LSD",\[\],\{"token":"([^"]+)"', r_init.text)
                or re.search(r'name="lsd"\s+value="([^"]+)"', r_init.text)
            )
            lsd = lsd_match.group(1) if lsd_match else secrets.token_hex(12)

            for doc_id in ("27130156389949648", "27128499623469141"):
                variables = {
                    "shortcode": shortcode,
                    "__relay_internal__pv__PolarisAIGMMediaWebLabelEnabledrelayprovider": False,
                }
                gql_data = {
                    "variables": json.dumps(variables, separators=(",", ":")),
                    "doc_id": doc_id,
                    "server_timestamps": "true",
                    "lsd": lsd,
                }
                gql_headers = {
                    **headers,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "X-Fb-Friendly-Name": "PolarisLoggedOutDesktopWWWPostRootContentQuery",
                    "X-Fb-Lsd": lsd,
                    "X-IG-App-ID": "936619743392459",
                    "X-ASBD-ID": "129477",
                    "X-CSRFToken": sess.cookies.get("csrftoken", ""),
                }
                gr = sess.post("https://www.instagram.com/graphql/query/", data=gql_data, headers=gql_headers, timeout=10)
                if gr.status_code == 200 and gr.headers.get("content-type", "").startswith("application/json"):
                    gdata = gr.json()
                    media_data = gdata.get("data", {}).get("xdt_shortcode_media") or gdata.get("data", {}).get("shortcode_media")
                    if media_data:
                        caption = (((media_data.get("edge_media_to_caption") or {}).get("edges") or [{}])[0].get("node") or {}).get("text") or "Instagram Post"
                        author = (media_data.get("owner") or {}).get("username") or "Instagram"
                        edges = (media_data.get("edge_sidecar_to_children") or {}).get("edges") or []
                        items_to_download = []
                        if edges:
                            for edge in edges[:50]:
                                node = edge.get("node") or {}
                                if node.get("is_video") and node.get("video_url"):
                                    items_to_download.append(("video", node.get("video_url")))
                                elif node.get("display_url"):
                                    items_to_download.append(("photo", node.get("display_url")))
                        else:
                            if media_data.get("is_video") and media_data.get("video_url"):
                                items_to_download.append(("video", media_data.get("video_url")))
                            elif media_data.get("display_url"):
                                items_to_download.append(("photo", media_data.get("display_url")))

                        downloaded: List[Path] = []
                        for idx, (m_type, m_url) in enumerate(items_to_download):
                            ext = ".mp4" if m_type == "video" else ".jpg"
                            fpath = temp_dir / f"ig_gql_{shortcode}_{idx}{ext}"
                            r_dl = sess.get(m_url, headers=headers, stream=(m_type == "video"), timeout=25)
                            if r_dl.status_code == 200:
                                with open(fpath, "wb") as f:
                                    for chunk in r_dl.iter_content(STREAM_CHUNK_SIZE):
                                        f.write(chunk)
                                if m_type == "video":
                                    downloaded.append(fpath)
                                else:
                                    v_img = sanitize_image_file(fpath)
                                    if v_img:
                                        downloaded.append(v_img)

                        if downloaded:
                            if len(downloaded) == 1:
                                target = downloaded[0]
                                mb = target.stat().st_size / (1024 * 1024)
                                is_vid = target.suffix.lower() in VIDEO_EXTS
                                thumb_file = self._extract_video_thumbnail(target, temp_dir) if is_vid else None
                                return {
                                    "type": "video" if is_vid else "photo",
                                    "file_path": target,
                                    "file_paths": [target],
                                    "dir_path": temp_dir,
                                    "title": caption,
                                    "uploader": author,
                                    "duration": 0,
                                    "thumbnail": None,
                                    "thumb_file": thumb_file,
                                    "filesize_mb": mb,
                                }
                            else:
                                mb = sum(f.stat().st_size for f in downloaded) / (1024 * 1024)
                                return {
                                    "type": "album",
                                    "file_path": downloaded[0],
                                    "file_paths": downloaded,
                                    "dir_path": temp_dir,
                                    "title": caption,
                                    "uploader": author,
                                    "duration": 0,
                                    "thumbnail": None,
                                    "filesize_mb": mb,
                                }
        except Exception as e:
            logger.debug("Instagram GraphQL fallback failed for %s: %s", shortcode, e)

        # Strategy 5: OpenGraph & Embed extraction (handles photo & video posts)
        try:
            embed_candidates = [
                f"https://www.instagram.com/p/{shortcode}/embed/captioned/",
                f"https://eeinstagram.com/p/{shortcode}/",
            ]
            for embed_url in embed_candidates:
                try:
                    r_emb = requests.get(embed_url, headers=headers, timeout=10)
                    if r_emb.status_code == 200 and len(r_emb.text) > 200:
                        soup = BeautifulSoup(r_emb.text, "html.parser") if BeautifulSoup else None
                        og_vid = None
                        og_img = None
                        og_title = "Instagram Post"

                        if soup:
                            v_tag = soup.find("meta", property="og:video") or soup.find("meta", property="og:video:secure_url")
                            if v_tag and v_tag.get("content"):
                                og_vid = v_tag["content"]
                            i_tag = soup.find("meta", property="og:image") or soup.find("meta", property="og:image:secure_url")
                            if i_tag and i_tag.get("content") and "static.cdninstagram.com" not in i_tag["content"]:
                                og_img = i_tag["content"]
                            t_tag = soup.find("meta", property="og:title")
                            if t_tag and t_tag.get("content"):
                                og_title = t_tag["content"]

                        if not og_vid:
                            vid_match = re.search(r'property="og:video(?::secure_url)?"\s+content="([^"]+)"', r_emb.text)
                            if vid_match:
                                og_vid = vid_match.group(1)
                        if not og_img:
                            img_match = re.search(r'property="og:image(?::secure_url)?"\s+content="([^"]+)"', r_emb.text)
                            if img_match and "static.cdninstagram.com" not in img_match.group(1):
                                og_img = img_match.group(1)

                        if og_vid:
                            fpath = temp_dir / f"ig_emb_{shortcode}.mp4"
                            r_v = requests.get(og_vid, headers=headers, stream=True, timeout=25)
                            if r_v.status_code == 200:
                                with open(fpath, "wb") as f:
                                    for chunk in r_v.iter_content(STREAM_CHUNK_SIZE):
                                        f.write(chunk)
                                if fpath.stat().st_size > 1024:
                                    mb = fpath.stat().st_size / (1024 * 1024)
                                    thumb_file = self._extract_video_thumbnail(fpath, temp_dir)
                                    return {
                                        "type": "video",
                                        "file_path": fpath,
                                        "file_paths": [fpath],
                                        "dir_path": temp_dir,
                                        "title": og_title,
                                        "uploader": "Instagram",
                                        "duration": 0,
                                        "thumbnail": None,
                                        "thumb_file": thumb_file,
                                        "filesize_mb": mb,
                                    }
                        elif og_img:
                            fpath = temp_dir / f"ig_emb_{shortcode}.jpg"
                            r_i = requests.get(og_img, headers=headers, timeout=20)
                            if r_i.status_code == 200 and r_i.content:
                                with open(fpath, "wb") as f:
                                    f.write(r_i.content)
                                valid_img = sanitize_image_file(fpath)
                                if valid_img:
                                    mb = valid_img.stat().st_size / (1024 * 1024)
                                    return {
                                        "type": "photo",
                                        "file_path": valid_img,
                                        "file_paths": [valid_img],
                                        "dir_path": temp_dir,
                                        "title": og_title,
                                        "uploader": "Instagram",
                                        "duration": 0,
                                        "thumbnail": None,
                                        "filesize_mb": mb,
                                    }
                except Exception as e_emb:
                    logger.debug("Embed candidate %s failed: %s", embed_url, e_emb)
        except Exception as e:
            logger.debug("OpenGraph embed extraction failed for %s: %s", shortcode, e)

        # Strategy 6: Official Instagram public oEmbed API
        is_reel_link = any(p in url.lower() for p in ("/reel/", "/reels/", "/tv/"))
        if not is_reel_link:
            try:
                oembed_url = f"https://www.instagram.com/api/v1/oembed/?url={canonical_url}"
                r = requests.get(oembed_url, headers=headers, timeout=12)
                if r.status_code == 200:
                    data = r.json()
                    caption = data.get("title") or "Instagram Post"
                    author = data.get("author_name") or "Instagram"
                    thumb_url = data.get("thumbnail_url")
                    if thumb_url and "static.cdninstagram.com" not in thumb_url:
                        fpath = temp_dir / f"ig_{shortcode}.jpg"
                        resp = requests.get(thumb_url, headers=headers, timeout=20)
                        if resp.status_code == 200 and resp.content:
                            with open(fpath, "wb") as f:
                                f.write(resp.content)
                            valid_img = sanitize_image_file(fpath)
                            if valid_img:
                                mb = valid_img.stat().st_size / (1024 * 1024)
                                return {
                                    "type": "photo",
                                    "file_path": valid_img,
                                    "file_paths": [valid_img],
                                    "dir_path": temp_dir,
                                    "title": caption,
                                    "uploader": author,
                                    "duration": 0,
                                    "thumbnail": None,
                                    "filesize_mb": mb,
                                }
            except Exception as e:
                logger.debug("Instagram oEmbed API failed for %s: %s", shortcode, e)

        return None

    def _download_reddit(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Specialized multi-engine Reddit downloader.
        Downloads videos with full audio tracks, single photo posts, multi-photo albums/carousels,
        and GIFs without ever triggering Reddit account authentication or Cloudflare blocks.
        """
        if not requests:
            return None

        # 1. Normalize and resolve URL
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        url = resolve_reddit_url(url)
        clean_url = url.split("?")[0].rstrip("/")
        host = _get_url_host(clean_url)

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }

        # Step 1: Direct image link (i.redd.it, preview.redd.it, or image extensions)
        if host in ("i.redd.it", "preview.redd.it") or host.endswith(".i.redd.it") or any(clean_url.lower().endswith(ext) for ext in IMAGE_EXTS):
            try:
                r = requests.get(clean_url, headers=headers, stream=True, timeout=30)
                if r.status_code == 200:
                    ext = Path(clean_url).suffix or ".jpg"
                    if ext.lower() not in IMAGE_EXTS:
                        ext = ".jpg"
                    fpath = temp_dir / f"reddit_image_{uuid.uuid4().hex[:8]}{ext}"
                    with open(fpath, "wb") as f:
                        for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                            f.write(chunk)
                    valid_img = sanitize_image_file(fpath) or fpath
                    if valid_img.exists() and valid_img.stat().st_size > 100:
                        mb = valid_img.stat().st_size / (1024 * 1024)
                        return {
                            "type": "photo",
                            "file_path": valid_img,
                            "file_paths": [valid_img],
                            "dir_path": temp_dir,
                            "title": "Reddit Image",
                            "uploader": "Reddit",
                            "duration": 0,
                            "thumbnail": clean_url,
                            "filesize_mb": mb,
                        }
            except Exception as e:
                logger.warning(f"Direct Reddit image download failed: {e}")

        # Step 2: Direct v.redd.it or /video/ video link
        vid = extract_v_reddit_id(clean_url) or extract_v_reddit_id(url)
        if not vid and ("v.redd.it" in host or "/video/" in clean_url or "/video/" in url):
            vid = extract_reddit_video_id(clean_url) or extract_reddit_video_id(url)

        if vid and ("v.redd.it" in host or "/video/" in clean_url or "/video/" in url):
            hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
            try:
                res = self._download_ytdlp(hls_url, temp_dir, progress_callback=progress_callback)
                if res:
                    res["platform"] = "Reddit"
                    res["title"] = res.get("title") or "Reddit Video"
                    if res["title"] == "HLSPlaylist":
                        res["title"] = "Reddit Video"
                    return res
            except Exception as e:
                logger.info("Direct v.redd.it HLS download failed: %s", e)

        # Step 3: Jackhammer Media API (handles video, photo, and gallery/carousels)
        try:
            # Check gallery first
            gallery_res = requests.get(
                "https://jackhammer.pythonanywhere.com/reddit/media/gallery",
                params={"url": clean_url},
                timeout=10,
            )
            if gallery_res.status_code == 200 and gallery_res.text:
                try:
                    gallery_urls = json.loads(gallery_res.text)
                    if isinstance(gallery_urls, list) and len(gallery_urls) > 0:
                        post_title = "Reddit Album"
                        try:
                            t_res = requests.get(
                                "https://jackhammer.pythonanywhere.com/reddit/media/title",
                                params={"url": clean_url},
                                timeout=6,
                            )
                            if t_res.status_code == 200 and t_res.text.strip() and not t_res.text.strip().startswith("<"):
                                post_title = t_res.text.strip()
                        except Exception:
                            pass

                        downloaded_imgs: List[Path] = []
                        for idx, g_url in enumerate(gallery_urls):
                            try:
                                ext = Path(g_url.split("?")[0]).suffix or ".jpg"
                                if ext.lower() not in IMAGE_EXTS:
                                    ext = ".jpg"
                                fpath = temp_dir / f"reddit_gallery_{idx}_{uuid.uuid4().hex[:6]}{ext}"
                                r_img = requests.get(g_url, headers=headers, timeout=25)
                                if r_img.status_code == 200 and r_img.content:
                                    fpath.write_bytes(r_img.content)
                                    clean_img = sanitize_image_file(fpath) or fpath
                                    if clean_img.exists() and clean_img.stat().st_size > 100:
                                        downloaded_imgs.append(clean_img)
                            except Exception as ge:
                                logger.warning(f"Error downloading gallery item {idx}: {ge}")

                        if len(downloaded_imgs) == 1:
                            mb = downloaded_imgs[0].stat().st_size / (1024 * 1024)
                            return {
                                "type": "photo",
                                "file_path": downloaded_imgs[0],
                                "file_paths": downloaded_imgs,
                                "dir_path": temp_dir,
                                "title": post_title,
                                "uploader": "Reddit",
                                "duration": 0,
                                "thumbnail": gallery_urls[0],
                                "filesize_mb": mb,
                            }
                        elif len(downloaded_imgs) > 1:
                            mb = sum(f.stat().st_size for f in downloaded_imgs) / (1024 * 1024)
                            return {
                                "type": "album",
                                "file_path": downloaded_imgs[0],
                                "file_paths": downloaded_imgs,
                                "dir_path": temp_dir,
                                "title": post_title,
                                "uploader": "Reddit",
                                "duration": 0,
                                "thumbnail": gallery_urls[0],
                                "filesize_mb": mb,
                            }
                except (json.JSONDecodeError, ValueError):
                    pass

            # Check single media (video or photo)
            media_res = requests.get(
                "https://jackhammer.pythonanywhere.com/reddit/media/downloader",
                params={"url": clean_url},
                timeout=10,
            )
            if media_res.status_code == 200 and media_res.text and media_res.text.strip().startswith("http"):
                resolved_media = media_res.text.strip().strip('"')
                post_title = "Reddit Post"
                try:
                    t_res = requests.get(
                        "https://jackhammer.pythonanywhere.com/reddit/media/title",
                        params={"url": clean_url},
                        timeout=6,
                    )
                    if t_res.status_code == 200 and t_res.text.strip() and not t_res.text.strip().startswith("<"):
                        post_title = t_res.text.strip()
                except Exception:
                    pass

                # If resolved to v.redd.it video
                if "v.redd.it" in resolved_media:
                    vid = extract_v_reddit_id(resolved_media)
                    if vid:
                        hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
                        try:
                            res = self._download_ytdlp(hls_url, temp_dir, progress_callback=progress_callback)
                            if res:
                                res["platform"] = "Reddit"
                                res["title"] = post_title
                                return res
                        except Exception as e:
                            logger.info("yt-dlp via Jackhammer HLS failed: %s", e)

                # If resolved to i.redd.it / image URL
                elif any(resolved_media.lower().endswith(ext) for ext in IMAGE_EXTS) or "i.redd.it" in resolved_media or "preview.redd.it" in resolved_media:
                    fpath = temp_dir / f"reddit_image_{uuid.uuid4().hex[:8]}.jpg"
                    r_img = requests.get(resolved_media, headers=headers, timeout=25)
                    if r_img.status_code == 200 and r_img.content:
                        fpath.write_bytes(r_img.content)
                        clean_img = sanitize_image_file(fpath) or fpath
                        if clean_img.exists() and clean_img.stat().st_size > 100:
                            mb = clean_img.stat().st_size / (1024 * 1024)
                            return {
                                "type": "photo",
                                "file_path": clean_img,
                                "file_paths": [clean_img],
                                "dir_path": temp_dir,
                                "title": post_title,
                                "uploader": "Reddit",
                                "duration": 0,
                                "thumbnail": resolved_media,
                                "filesize_mb": mb,
                            }
        except Exception as jh_err:
            logger.debug(f"Jackhammer API attempt error: {jh_err}")

        # Step 4: RapidSave video extractor (skip non-media HTML landing pages)
        for save_endpoint in ("https://rapidsave.com/info?url=",):
            try:
                rs_url = f"{save_endpoint}{quote(clean_url, safe='')}"
                resp = requests.get(rs_url, headers=headers, timeout=12)
                if resp.status_code == 200 and BeautifulSoup:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    dl_btn = soup.find("a", class_="downloadbutton")
                    if dl_btn and dl_btn.get("href"):
                        dl_href = dl_btn["href"]
                        post_title_el = soup.find("h2", class_="text-truncate") or soup.find("h2") or soup.find("h1")
                        page_title = post_title_el.text.strip() if post_title_el else "Reddit Video"

                        # Try HLS first for best audio/video quality
                        m_hls_vid = re.search(r"v\.redd\.it(?:/|%2F)([a-zA-Z0-9_-]+)", dl_href)
                        if m_hls_vid:
                            vid = m_hls_vid.group(1)
                            hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
                            try:
                                res = self._download_ytdlp(hls_url, temp_dir, progress_callback=progress_callback)
                                if res:
                                    res["platform"] = "Reddit"
                                    res["title"] = page_title
                                    return res
                            except Exception as e:
                                logger.info("yt-dlp via RapidSave HLS failed, trying direct stream: %s", e)

                        # Direct stream from RapidSave (validate not HTML/text)
                        target_dl = dl_href if dl_href.startswith("http") else f"https://rapidsave.com{dl_href}"
                        fpath = temp_dir / f"reddit_{uuid.uuid4().hex[:8]}.mp4"
                        dl_hdrs = dict(headers)
                        dl_hdrs["Referer"] = "https://rapidsave.com/"
                        r = requests.get(target_dl, headers=dl_hdrs, stream=True, timeout=60)
                        ctype = (r.headers.get("content-type") or "").lower()
                        if r.status_code == 200 and "text/html" not in ctype and "text/plain" not in ctype:
                            with open(fpath, "wb") as f:
                                for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                                    f.write(chunk)
                            head_bytes = fpath.read_bytes()[:64].lstrip().lower() if fpath.exists() else b""
                            is_valid_mp4 = (
                                fpath.exists()
                                and fpath.stat().st_size > 2000
                                and not head_bytes.startswith((b"<html", b"<!doc", b"<head", b"{"))
                            )
                            if is_valid_mp4:
                                mb = fpath.stat().st_size / (1024 * 1024)
                                thumb_file = self._extract_video_thumbnail(fpath, temp_dir)
                                return {
                                    "type": "video",
                                    "file_path": fpath,
                                    "file_paths": [fpath],
                                    "dir_path": temp_dir,
                                    "title": page_title,
                                    "uploader": "Reddit",
                                    "duration": self._get_file_duration(fpath),
                                    "thumbnail": None,
                                    "thumb_file": thumb_file,
                                    "filesize_mb": mb,
                                }
                            fpath.unlink(missing_ok=True)
            except Exception as rs_err:
                logger.debug("Save service extraction failed: %s", rs_err)

        # Step 5: vxreddit parser (handles albums, single photos, and video fallback)
        try:
            clean_reddit_url = re.sub(r"/gallery/([a-zA-Z0-9]+)", r"/comments/\1", clean_url)
            vx_url = re.sub(r"https?://(?:www\.|old\.)?reddit\.com", "https://vxreddit.com", clean_reddit_url)
            if "vxreddit.com" not in vx_url:
                m_rid = re.search(r"redd\.it/([a-zA-Z0-9]+)", clean_url)
                if m_rid:
                    vx_url = f"https://vxreddit.com/comments/{m_rid.group(1)}"

            vx_headers = {"User-Agent": "TelegramBot (like TwitterBot)"}
            resp = requests.get(vx_url, headers=vx_headers, timeout=12)
            if resp.status_code == 200 and BeautifulSoup:
                soup = BeautifulSoup(resp.text, "html.parser")
                title_meta = soup.find("meta", property="og:title")
                title = title_meta["content"].strip() if title_meta and title_meta.get("content") else "Reddit Post"
                if title == "vxReddit":
                    title = "Reddit Post"

                # Check if it has a video
                vid_meta = soup.find("meta", property="og:video") or soup.find("meta", property="twitter:player:stream")
                if vid_meta and vid_meta.get("content"):
                    vid_content = vid_meta["content"]
                    vid = extract_v_reddit_id(vid_content)
                    if vid:
                        hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
                        try:
                            res = self._download_ytdlp(hls_url, temp_dir, progress_callback=progress_callback)
                            if res:
                                res["platform"] = "Reddit"
                                res["title"] = title
                                return res
                        except Exception:
                            pass

                    # Stream direct video
                    fpath = temp_dir / f"reddit_video_{uuid.uuid4().hex[:8]}.mp4"
                    r_vid = requests.get(vid_content, headers=vx_headers, stream=True, timeout=60)
                    ctype_v = (r_vid.headers.get("content-type") or "").lower()
                    if r_vid.status_code == 200 and "text/html" not in ctype_v:
                        with open(fpath, "wb") as f:
                            for chunk in r_vid.iter_content(STREAM_CHUNK_SIZE):
                                f.write(chunk)
                        head_v = fpath.read_bytes()[:64].lstrip().lower() if fpath.exists() else b""
                        if fpath.exists() and fpath.stat().st_size > 2000 and not head_v.startswith((b"<html", b"<!doc")):
                            mb = fpath.stat().st_size / (1024 * 1024)
                            thumb_file = self._extract_video_thumbnail(fpath, temp_dir)
                            return {
                                "type": "video",
                                "file_path": fpath,
                                "file_paths": [fpath],
                                "dir_path": temp_dir,
                                "title": title,
                                "uploader": "Reddit",
                                "duration": self._get_file_duration(fpath),
                                "thumbnail": None,
                                "thumb_file": thumb_file,
                                "filesize_mb": mb,
                            }
                        fpath.unlink(missing_ok=True)

                # Check images
                img_metas = soup.find_all("meta", property="og:image")
                img_urls = []
                for im in img_metas:
                    c = im.get("content")
                    if c and c not in img_urls and not any(skip in c for skip in ("redditstatic", "favicon")):
                        img_urls.append(c)

                if img_urls:
                    downloaded_images: List[Path] = []
                    for idx, i_url in enumerate(img_urls):
                        try:
                            ext = Path(i_url.split("?")[0]).suffix or ".jpg"
                            fpath = temp_dir / f"reddit_{idx}_{uuid.uuid4().hex[:6]}{ext}"
                            r_img = requests.get(i_url, headers=headers, timeout=20)
                            if r_img.status_code == 200 and r_img.content:
                                fpath.write_bytes(r_img.content)
                                valid = sanitize_image_file(fpath) or fpath
                                if valid and valid.exists() and valid.stat().st_size > 100:
                                    downloaded_images.append(valid)
                        except Exception as e:
                            logger.warning("Error downloading reddit image %s: %s", i_url, e)

                    if len(downloaded_images) == 1:
                        mb = downloaded_images[0].stat().st_size / (1024 * 1024)
                        return {
                            "type": "photo",
                            "file_path": downloaded_images[0],
                            "file_paths": downloaded_images,
                            "dir_path": temp_dir,
                            "title": title,
                            "uploader": "Reddit",
                            "duration": 0,
                            "thumbnail": img_urls[0],
                            "filesize_mb": mb,
                        }
                    elif len(downloaded_images) > 1:
                        mb = sum(f.stat().st_size for f in downloaded_images) / (1024 * 1024)
                        return {
                            "type": "album",
                            "file_path": downloaded_images[0],
                            "file_paths": downloaded_images,
                            "dir_path": temp_dir,
                            "title": title,
                            "uploader": "Reddit",
                            "duration": 0,
                            "thumbnail": img_urls[0],
                            "filesize_mb": mb,
                        }
        except Exception as vx_err:
            logger.debug("vxreddit extraction failed: %s", vx_err)

        # Step 6: Direct yt-dlp attempt on Reddit URL
        try:
            res = self._download_ytdlp(clean_url, temp_dir, progress_callback=progress_callback)
            if res:
                res["platform"] = "Reddit"
                return res
        except Exception as e:
            logger.debug("Direct yt-dlp Reddit download failed: %s", e)

        return None

    def _get_file_duration(self, file_path: Path) -> int:
        """Extract media duration in seconds using ffmpeg."""
        try:
            cmd = [FFMPEG_EXE, "-i", str(file_path)]
            p = subprocess.run(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, timeout=8)
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", p.stderr)
            if m:
                h, mn, s = m.groups()
                return int(int(h) * 3600 + int(mn) * 60 + float(s))
        except Exception:
            pass
        return 0

    def _download_reddit_audio(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Download Reddit video post audio as 192k MP3 with accurate title & metadata."""
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        url = resolve_reddit_url(url)
        clean_url = url.split("?")[0].rstrip("/")
        vid = extract_v_reddit_id(clean_url) or extract_v_reddit_id(url)
        post_title: Optional[str] = None
        discovered_audio_url: Optional[str] = None
        is_confirmed_silent = False

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }

        # 1. Check Jackhammer API for direct v.redd.it link & title
        if requests:
            try:
                t_res = requests.get(
                    "https://jackhammer.pythonanywhere.com/reddit/media/title",
                    params={"url": clean_url},
                    timeout=5,
                )
                if t_res.status_code == 200 and t_res.text.strip() and not t_res.text.strip().startswith("<"):
                    post_title = t_res.text.strip()
            except Exception:
                pass

            if not vid:
                try:
                    media_res = requests.get(
                        "https://jackhammer.pythonanywhere.com/reddit/media/downloader",
                        params={"url": clean_url},
                        timeout=7,
                    )
                    if media_res.status_code == 200 and media_res.text and "v.redd.it" in media_res.text:
                        vid = extract_v_reddit_id(media_res.text.strip().strip('"'))
                except Exception:
                    pass

        # 2. Inspect RapidSave / RedditSave
        if requests and (not vid or not discovered_audio_url or not post_title):
            for save_endpoint in ("https://rapidsave.com/info?url=", "https://redditsave.com/info?url="):
                try:
                    rs_url = f"{save_endpoint}{quote(clean_url, safe='')}"
                    resp = requests.get(rs_url, headers=headers, timeout=10)
                    if resp.status_code == 200 and BeautifulSoup:
                        soup = BeautifulSoup(resp.text, "html.parser")
                        if not post_title:
                            post_title_el = soup.find("h2", class_="text-truncate") or soup.find("h2") or soup.find("h1")
                            if post_title_el and post_title_el.text.strip():
                                post_title = post_title_el.text.strip()

                        dl_btns = soup.find_all("a", class_="downloadbutton") or soup.find_all("a")
                        for btn in dl_btns:
                            href = btn.get("href", "")
                            if not href:
                                continue
                            if "audio_url=false" in href:
                                is_confirmed_silent = True
                            m_aud = re.search(r"audio_url=(https?%3A%2F%2F[^\s&\"']+)", href)
                            if m_aud:
                                discovered_audio_url = unquote(m_aud.group(1))
                            elif re.search(r"audio_url=(https?://[^\s&\"']+)", href):
                                discovered_audio_url = re.search(r"audio_url=(https?://[^\s&\"']+)", href).group(1)

                            if not vid:
                                vid = extract_v_reddit_id(href)
                        if vid or discovered_audio_url:
                            break
                except Exception:
                    pass

        # 3. Check vxreddit for metadata, video ID and audio URL
        if requests and (not vid or not discovered_audio_url or not post_title):
            try:
                clean_reddit_url = re.sub(r"/gallery/([a-zA-Z0-9]+)", r"/comments/\1", clean_url)
                vx_url = re.sub(r"https?://(?:www\.|old\.)?reddit\.com", "https://vxreddit.com", clean_reddit_url)
                if "vxreddit.com" not in vx_url:
                    m_rid = re.search(r"redd\.it/([a-zA-Z0-9]+)", clean_url)
                    if m_rid:
                        vx_url = f"https://vxreddit.com/comments/{m_rid.group(1)}"

                resp = requests.get(vx_url, headers={"User-Agent": "TelegramBot"}, timeout=10)
                if resp.status_code == 200 and BeautifulSoup:
                    soup = BeautifulSoup(resp.text, "html.parser")
                    if not post_title:
                        title_meta = soup.find("meta", property="og:title")
                        if title_meta and title_meta.get("content"):
                            cand_t = title_meta["content"].strip()
                            if cand_t and cand_t != "vxReddit":
                                post_title = cand_t

                    vid_meta = soup.find("meta", property="og:video") or soup.find("meta", property="twitter:player:stream")
                    if vid_meta and vid_meta.get("content"):
                        v_content = vid_meta["content"]
                        if not vid:
                            vid = extract_v_reddit_id(v_content)
                        m_vx_aud = re.search(r"audio_url=(https?%3A%2F%2F[^\s&\"']+)", v_content)
                        if m_vx_aud:
                            discovered_audio_url = unquote(m_vx_aud.group(1))
                        elif re.search(r"audio_url=(https?://[^\s&\"']+)", v_content):
                            discovered_audio_url = re.search(r"audio_url=(https?://[^\s&\"']+)", v_content).group(1)
            except Exception:
                pass

        final_title = post_title or "Reddit Audio"

        # 4. Direct Audio Stream Extraction (instantaneous, high fidelity)
        audio_candidates = []
        if discovered_audio_url:
            audio_candidates.append(discovered_audio_url)
        if vid:
            audio_candidates.extend([
                f"https://v.redd.it/{vid}/audio",
                f"https://v.redd.it/{vid}/DASH_audio.mp4",
                f"https://v.redd.it/{vid}/DASH_AUDIO_128.mp4",
                f"https://v.redd.it/{vid}/DASH_audio_128.mp4",
                f"https://v.redd.it/{vid}/DASH_AUDIO_64.mp4",
            ])

        if requests and audio_candidates:
            for cand_url in audio_candidates:
                try:
                    r_head = requests.head(cand_url, headers=headers, timeout=5, allow_redirects=True)
                    if r_head.status_code == 200:
                        raw_ext = ".mp4" if "mp4" in cand_url else ".aac"
                        raw_temp = temp_dir / f"reddit_raw_audio_{uuid.uuid4().hex[:8]}{raw_ext}"
                        r_stream = requests.get(cand_url, headers=headers, stream=True, timeout=30)
                        if r_stream.status_code == 200:
                            with open(raw_temp, "wb") as f:
                                for chunk in r_stream.iter_content(STREAM_CHUNK_SIZE):
                                    f.write(chunk)
                            if raw_temp.exists() and raw_temp.stat().st_size > 1000:
                                out_mp3 = temp_dir / f"reddit_audio_{uuid.uuid4().hex[:8]}.mp3"
                                cmd = [
                                    FFMPEG_EXE, "-y", "-i", str(raw_temp),
                                    "-vn", "-acodec", "libmp3lame", "-ab", "192k",
                                    "-metadata", f"title={final_title}",
                                    "-metadata", "artist=Reddit",
                                    str(out_mp3)
                                ]
                                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                                raw_temp.unlink(missing_ok=True)
                                if out_mp3.exists() and out_mp3.stat().st_size > 1000:
                                    mb = out_mp3.stat().st_size / (1024 * 1024)
                                    dur = self._get_file_duration(out_mp3)
                                    return {
                                        "type": "audio",
                                        "file_path": out_mp3,
                                        "file_paths": [out_mp3],
                                        "dir_path": temp_dir,
                                        "title": final_title,
                                        "uploader": "Reddit",
                                        "duration": dur,
                                        "thumbnail": None,
                                        "filesize_mb": mb,
                                    }
                except Exception as stream_err:
                    logger.debug("Direct audio stream candidate %s failed: %s", cand_url, stream_err)

        # 5. HLS Playlist extraction via yt-dlp
        if vid and yt_dlp:
            hls_url = f"https://v.redd.it/{vid}/HLSPlaylist.m3u8"
            ydl_opts = self._get_ydl_base_opts(for_audio=True, target_url=hls_url)
            ydl_opts.update({
                "paths": {"home": temp_dir.as_posix()},
                "outtmpl": {"default": "%(id).30s.%(ext)s"},
                "format": "bestaudio/best",
                "writethumbnail": False,
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    },
                    {
                        "key": "FFmpegMetadata",
                        "add_metadata": True,
                    },
                ],
            })
            hooks = self._make_ytdlp_progress_hook(progress_callback)
            if hooks:
                ydl_opts["progress_hooks"] = hooks

            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(hls_url, download=True)
                    mp3_files = list(temp_dir.glob("*.mp3"))
                    if mp3_files:
                        fpath = mp3_files[0]
                        mb = fpath.stat().st_size / (1024 * 1024)
                        dur = int(info.get("duration") or 0)
                        if dur <= 0:
                            dur = self._get_file_duration(fpath)
                        return {
                            "type": "audio",
                            "file_path": fpath,
                            "file_paths": [fpath],
                            "dir_path": temp_dir,
                            "title": final_title,
                            "uploader": "Reddit",
                            "duration": dur,
                            "thumbnail": None,
                            "filesize_mb": mb,
                        }
            except Exception as e:
                logger.info(f"HLS audio extraction failed: {e}")

        # 6. Fallback: Download video first via _download_reddit and extract audio with ffmpeg
        try:
            vid_res = self._download_reddit(clean_url, temp_dir, progress_callback)
            if vid_res and vid_res.get("type") == "video" and vid_res.get("file_path"):
                v_path = Path(vid_res["file_path"])
                if v_path.exists():
                    # Probe if video actually contains an audio stream
                    has_audio = False
                    try:
                        p_probe = subprocess.run(
                            [FFMPEG_EXE, "-i", str(v_path)],
                            stderr=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            text=True,
                            timeout=8,
                        )
                        if "Audio:" in p_probe.stderr:
                            has_audio = True
                    except Exception:
                        has_audio = True

                    if not has_audio:
                        v_path.unlink(missing_ok=True)
                        raise DownloaderError("This Reddit video does not contain an audio track (silent video/GIF).")

                    out_mp3 = temp_dir / f"reddit_audio_{uuid.uuid4().hex[:8]}.mp3"
                    cmd = [
                        FFMPEG_EXE, "-y", "-i", str(v_path),
                        "-vn", "-acodec", "libmp3lame", "-ab", "192k",
                        "-metadata", f"title={vid_res.get('title') or final_title}",
                        "-metadata", "artist=Reddit",
                        str(out_mp3)
                    ]
                    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                    v_path.unlink(missing_ok=True)
                    if out_mp3.exists() and out_mp3.stat().st_size > 1000:
                        mb = out_mp3.stat().st_size / (1024 * 1024)
                        dur = vid_res.get("duration") or self._get_file_duration(out_mp3)
                        return {
                            "type": "audio",
                            "file_path": out_mp3,
                            "file_paths": [out_mp3],
                            "dir_path": temp_dir,
                            "title": vid_res.get("title") or final_title,
                            "uploader": "Reddit",
                            "duration": dur,
                            "thumbnail": None,
                            "filesize_mb": mb,
                        }
        except DownloaderError:
            raise
        except Exception as e:
            logger.warning(f"Reddit fallback video-to-audio extraction failed: {e}")

        if is_confirmed_silent:
            raise DownloaderError("This Reddit video does not contain an audio track (silent video/GIF).")

        return None

    def _download_github(
        self,
        url: str,
        temp_dir: Path,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Download GitHub repository as a ZIP archive or download direct raw/release assets."""
        if not requests:
            raise DownloaderError("Network library unavailable for GitHub download.")

        # 1. Direct raw file download
        if "raw.githubusercontent.com" in url or "/raw/" in url:
            fname = Path(url.split("?")[0]).name or "file.bin"
            target = temp_dir / fname
            r = requests.get(url, stream=True, timeout=60)
            if r.status_code == 200:
                with open(target, "wb") as f:
                    for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                        f.write(chunk)
                target, parts, _, is_split, mb = self._enforce_size_or_split(
                    target, temp_dir, media_type="document", platform_label="GitHub"
                )
                return {
                    "type": "document",
                    "file_path": target,
                    "file_paths": parts,
                    "dir_path": temp_dir,
                    "title": fname,
                    "uploader": "GitHub",
                    "filesize_mb": mb,
                    "is_split": is_split,
                    "platform": "GitHub",
                }

        # 2. Repository ZIP archive download
        path = urlparse(url).path.strip("/")
        if path.endswith(".git"):
            path = path[:-4]
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2:
            owner, repo = parts[0], parts[1]
            zip_target = temp_dir / f"{repo}.zip"
            # Try main branch then master branch
            success = False
            for branch in ("main", "master"):
                zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
                try:
                    r = requests.get(zip_url, stream=True, timeout=60)
                    if r.status_code == 200:
                        with open(zip_target, "wb") as f:
                            for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                                f.write(chunk)
                        if zip_target.exists() and zip_target.stat().st_size > 100:
                            success = True
                            break
                except Exception:
                    pass

            if success:
                zip_target, parts, _, is_split, mb = self._enforce_size_or_split(
                    zip_target, temp_dir, media_type="document", platform_label="GitHub"
                )
                return {
                    "type": "document",
                    "file_path": zip_target,
                    "file_paths": parts,
                    "dir_path": temp_dir,
                    "title": f"{repo} (GitHub Repository)",
                    "uploader": owner,
                    "filesize_mb": mb,
                    "is_split": is_split,
                    "platform": "GitHub",
                }

        raise DownloaderError(f"Unable to download GitHub repository from {url}. Please ensure the repository is public.")

    def _download_profile_avatar(
        self,
        platform: str,
        username: str,
        profile_url: str,
        temp_dir: Path,
    ) -> Dict[str, Any]:
        """
        Extract and download full-resolution profile picture/avatar for a user.
        Supports Instagram, GitHub, Telegram, X (Twitter), YouTube, TikTok, Reddit, Pinterest, Threads.
        """
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        avatar_url: Optional[str] = None
        avatar_candidates: List[Tuple[str, Optional[str]]] = []
        name: str = username
        bio: str = ""
        plat_lower = platform.lower()

        def _add_candidate(cand_url: Optional[str], referer: Optional[str] = None) -> None:
            if not cand_url:
                return
            u_clean = html.unescape(cand_url.strip())
            if u_clean.startswith("//"):
                u_clean = "https:" + u_clean
            if not u_clean.startswith("http"):
                return
            if all(u_clean != existing_u for existing_u, _ in avatar_candidates):
                avatar_candidates.append((u_clean, referer))

        # 1. GitHub
        if "github" in plat_lower or plat_lower == "gh":
            profile_url = profile_url or f"https://github.com/{username}"
            if requests:
                try:
                    r = requests.get(f"https://api.github.com/users/{username}", headers=headers, timeout=12)
                    if r.status_code == 200:
                        data = r.json()
                        raw_av = data.get("avatar_url")
                        if raw_av:
                            avatar_url = raw_av.split("?")[0] + "?s=1024"
                        name = data.get("name") or username
                        bio = data.get("bio") or ""
                except Exception as e:
                    logger.debug("GitHub API profile fetch error: %s", e)
            if not avatar_url:
                avatar_url = f"https://avatars.githubusercontent.com/{username}"

        # 2. Telegram
        elif "telegram" in plat_lower or plat_lower == "tg":
            profile_url = profile_url or f"https://t.me/{username}"
            if requests and BeautifulSoup:
                try:
                    for preview_url in (f"https://t.me/s/{username}", profile_url):
                        r = requests.get(preview_url, headers=headers, timeout=12)
                        if r.status_code == 200:
                            soup = BeautifulSoup(r.text, "html.parser")
                            og_img = soup.find("meta", property="og:image")
                            og_title = soup.find("meta", property="og:title")
                            og_desc = soup.find("meta", property="og:description")
                            if og_img and og_img.get("content"):
                                avatar_url = og_img.get("content")
                            if og_title and og_title.get("content"):
                                name = og_title.get("content").strip()
                            if og_desc and og_desc.get("content"):
                                bio = og_desc.get("content").strip()
                            if avatar_url:
                                break
                except Exception as e:
                    logger.debug("Telegram profile fetch error: %s", e)

        # 3. Twitter / X
        elif "twitter" in plat_lower or plat_lower in ("x", "x (twitter)"):
            profile_url = profile_url or f"https://x.com/{username}"
            if requests:
                try:
                    r = requests.get(f"https://api.fxtwitter.com/{username}", headers=headers, timeout=12)
                    if r.status_code == 200:
                        u_data = r.json().get("user", {})
                        raw_av = u_data.get("avatar_url", "")
                        if raw_av:
                            avatar_url = raw_av.replace("_normal.", ".")
                        name = u_data.get("name") or username
                        bio = u_data.get("description") or ""
                except Exception as e:
                    logger.debug("FxTwitter avatar fetch error: %s", e)
            if not avatar_url and requests and BeautifulSoup:
                try:
                    r = requests.get(f"https://x.com/{username}", headers=headers, timeout=10)
                    if r.status_code == 200:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        if og_img and og_img.get("content"):
                            avatar_url = og_img.get("content").replace("_normal.", ".")
                except Exception:
                    pass

        # 4. Instagram
        elif "instagram" in plat_lower or plat_lower == "ig":
            profile_url = profile_url or f"https://www.instagram.com/{username}/"
            client = cffi_requests if cffi_requests else requests
            kwargs = {"impersonate": "chrome124"} if cffi_requests else {}

            def _get_ig_cookie_header() -> str:
                parts: List[str] = []
                sess_id = os.getenv("INSTAGRAM_SESSION_ID", "").strip()
                if sess_id:
                    parts.append(f"sessionid={sess_id}")
                raw_env_cookies = os.getenv("INSTAGRAM_COOKIES", "").strip()
                if raw_env_cookies:
                    parts.append(raw_env_cookies.rstrip(";"))
                cookie_file = getattr(config, "COOKIES_FILE", None)
                if cookie_file and Path(cookie_file).exists():
                    try:
                        for line in Path(cookie_file).read_text(encoding="utf-8", errors="ignore").splitlines():
                            s = line.strip()
                            if not s or s.startswith("#"):
                                continue
                            cols = s.split("\t")
                            if len(cols) == 7 and "instagram.com" in cols[0].lower():
                                parts.append(f"{cols[5]}={cols[6]}")
                    except Exception:
                        pass
                return "; ".join(p for p in parts if p)

            # Strategy A: Cookie-authenticated web profile info + instaloader (works even on private accounts followed)
            ig_cookie_hdr = _get_ig_cookie_header()
            if client and ig_cookie_hdr:
                try:
                    ig_headers = dict(headers)
                    ig_headers["X-IG-App-ID"] = "936619743392459"
                    ig_headers["Cookie"] = ig_cookie_hdr
                    ig_headers["Referer"] = f"https://www.instagram.com/{username}/"
                    r = client.get(
                        f"https://www.instagram.com/api/v1/users/web_profile_info/?username={username}",
                        headers=ig_headers,
                        timeout=12,
                        **kwargs,
                    )
                    if r.status_code == 200:
                        u_data = r.json().get("data", {}).get("user", {})
                        hd_pic = u_data.get("profile_pic_url_hd") or u_data.get("profile_pic_url")
                        if hd_pic:
                            _add_candidate(hd_pic)
                            avatar_url = hd_pic
                        name = u_data.get("full_name") or username
                        bio = u_data.get("biography") or ""
                except Exception as e:
                    logger.debug("Instagram auth web profile info error: %s", e)

            # Strategy A0: SaveInsta & Snapinsta via Chrome TLS impersonation (returns uncropped 1080x1080 CDN URLs)
            if not avatar_candidates and client:
                for site_base, path_suffix in (
                    ("https://saveinsta.to", "/en/profile"),
                    ("https://snapinsta.to", "/en"),
                ):
                    try:
                        s_headers = {
                            "User-Agent": headers["User-Agent"],
                            "Referer": site_base + path_suffix,
                        }
                        h_resp = client.get(site_base + path_suffix, headers=s_headers, timeout=10, **kwargs)
                        h_page = getattr(h_resp, "text", "") or ""
                        k_exp_m = re.search(r'k_exp\s*=\s*["\']([^"\']+)["\']', h_page)
                        k_token_m = re.search(r'k_token\s*=\s*["\']([^"\']+)["\']', h_page)
                        if not (k_exp_m and k_token_m):
                            continue
                        target_p_url = f"https://www.instagram.com/{username}/"
                        ajax_headers = {**s_headers, "X-Requested-With": "XMLHttpRequest", "Origin": site_base}
                        v_res = client.post(
                            f"{site_base}/api/userverify",
                            data={"url": target_p_url},
                            headers=ajax_headers,
                            timeout=10,
                            **kwargs,
                        ).json()
                        cftoken = v_res.get("token")
                        if not cftoken:
                            continue
                        s_res = client.post(
                            f"{site_base}/api/ajaxSearch",
                            data={
                                "q": target_p_url,
                                "t": "profile",
                                "lang": "en",
                                "v": "v2",
                                "k_exp": k_exp_m.group(1),
                                "k_token": k_token_m.group(1),
                                "cftoken": cftoken,
                            },
                            headers=ajax_headers,
                            timeout=14,
                            **kwargs,
                        ).json()
                        d_html = s_res.get("data", "") or ""
                        if not d_html:
                            continue
                        snap_links = re.findall(
                            r'https://(?:i|dl)\.snapcdn\.app/(?:photo|saveinsta)\?token=[^"\'\s<>]+',
                            d_html,
                        )
                        hd_urls: List[str] = []
                        proxy_urls: List[str] = []
                        thumb_urls: List[str] = []
                        for s_link in snap_links:
                            s_link_clean = html.unescape(s_link)
                            tok = urllib.parse.parse_qs(urllib.parse.urlparse(s_link_clean).query).get("token", [""])[0]
                            if not tok or "." not in tok:
                                continue
                            try:
                                payload_part = tok.split(".")[1]
                                padded = payload_part + "=" * (-len(payload_part) % 4)
                                decoded_data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
                                direct_av = decoded_data.get("url") or ""
                            except Exception:
                                continue
                            if not direct_av or ("fbcdn.net" not in direct_av and "cdninstagram.com" not in direct_av):
                                continue
                            # Avatar assets use t51.*-19 path; prefer full-size (no s150x150 / s320x320)
                            is_avatar_asset = "-19/" in direct_av or not hd_urls
                            is_small = any(sz in direct_av for sz in ("s150x150", "s320x320", "p150x150", "p320x320"))
                            if is_avatar_asset and not is_small:
                                hd_urls.append(direct_av)
                                proxy_urls.append(s_link_clean)
                            elif is_small:
                                thumb_urls.append(direct_av)
                        for u_cand in hd_urls + proxy_urls + thumb_urls:
                            _add_candidate(u_cand, referer=site_base + "/")
                        if avatar_candidates:
                            avatar_url = avatar_candidates[0][0]
                            logger.info("Retrieved HD Instagram avatar for @%s via %s", username, site_base)
                            break
                    except Exception as se:
                        logger.debug("%s profile avatar fetch error: %s", site_base, se)

            # Strategy B: High-definition mirrors (Dumpor / Greatfon via Chrome TLS impersonation + Referer)
            if client:
                for mirror_base in ("https://dumpor.io/v/", "https://greatfon.com/v/"):
                    try:
                        m_req = client.get(f"{mirror_base}{username}", headers=headers, timeout=10, **kwargs)
                        if m_req.status_code == 200 and m_req.text:
                            m_match = (
                                re.search(r'<img[^>]+src=["\']([^"\']+)["\'][^>]+alt=["\'][^"\']*avatar[^"\']*["\']', m_req.text, re.IGNORECASE)
                                or re.search(r'<img[^>]+alt=["\'][^"\']*avatar[^"\']*["\'][^>]+src=["\']([^"\']+)["\']', m_req.text, re.IGNORECASE)
                            )
                            if m_match:
                                m_url = m_match.group(1).strip()
                                _add_candidate(m_url, referer=mirror_base)
                                if not avatar_url:
                                    avatar_url = m_url
                                    logger.info("Retrieved HD avatar for @%s via mirror %s", username, mirror_base)
                                if BeautifulSoup:
                                    m_soup = BeautifulSoup(m_req.text, "html.parser")
                                    h1 = m_soup.find("h1")
                                    if h1 and h1.text:
                                        name = h1.text.strip()
                                    m_desc = m_soup.find("meta", attrs={"name": "description"}) or m_soup.find("meta", property="og:description")
                                    if m_desc and m_desc.get("content"):
                                        bio = m_desc.get("content").strip()
                                break
                    except Exception as me:
                        logger.debug("Instagram mirror fetch error from %s: %s", mirror_base, me)

            # Strategy C: Profile HTML fallback (prefer profile_pic_url_hd JSON over low-res 150x150 og:image)
            if client:
                try:
                    r = client.get(profile_url, headers=headers, timeout=12, **kwargs)
                    if r.status_code == 200:
                        hd_matches = re.findall(r'"profile_pic_url_hd":"([^"]+)"', r.text)
                        for m_hd in hd_matches:
                            _add_candidate(m_hd.replace(r"\u0026", "&"))
                        if BeautifulSoup:
                            soup = BeautifulSoup(r.text, "html.parser")
                            og_img = soup.find("meta", property="og:image")
                            og_title = soup.find("meta", property="og:title")
                            og_desc = soup.find("meta", property="og:description")
                            if og_img and og_img.get("content"):
                                _add_candidate(og_img.get("content"))
                            if og_title and og_title.get("content") and name == username:
                                title_text = og_title.get("content")
                                name = title_text.split("•")[0].strip() or username
                            if og_desc and og_desc.get("content") and not bio:
                                bio = og_desc.get("content").strip()
                        reg_matches = re.findall(r'"profile_pic_url":"([^"]+)"', r.text)
                        for m_reg in reg_matches:
                            _add_candidate(m_reg.replace(r"\u0026", "&"))
                        if not avatar_url and avatar_candidates:
                            avatar_url = avatar_candidates[0][0]
                except Exception as e:
                    logger.debug("Instagram HTML avatar scrape error: %s", e)

        # 5. YouTube
        elif "youtube" in plat_lower or plat_lower == "yt":
            profile_url = profile_url or f"https://www.youtube.com/@{username}"
            if requests and BeautifulSoup:
                try:
                    r = requests.get(profile_url, headers=headers, timeout=12)
                    if r.status_code == 200:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        og_title = soup.find("meta", property="og:title")
                        og_desc = soup.find("meta", property="og:description")
                        if og_img and og_img.get("content"):
                            raw_img = og_img.get("content")
                            avatar_url = re.sub(r"=s\d+[^=]*$", "=s1024-c-k-c0x00ffffff-no-rj", raw_img)
                        if og_title and og_title.get("content"):
                            name = og_title.get("content").strip()
                        if og_desc and og_desc.get("content"):
                            bio = og_desc.get("content").strip()
                except Exception as e:
                    logger.debug("YouTube profile fetch error: %s", e)

        # 6. Pinterest
        elif "pinterest" in plat_lower:
            profile_url = profile_url or f"https://www.pinterest.com/{username}/"
            if requests and BeautifulSoup:
                try:
                    r = requests.get(profile_url, headers=headers, timeout=12)
                    if r.status_code == 200:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        og_title = soup.find("meta", property="og:title")
                        og_desc = soup.find("meta", property="og:description")
                        if og_img and og_img.get("content"):
                            raw_img = og_img.get("content")
                            avatar_url = raw_img.replace("/75x75/", "/originals/").replace("/140x140/", "/originals/")
                        if og_title and og_title.get("content"):
                            name = og_title.get("content").split("|")[0].strip()
                        if og_desc and og_desc.get("content"):
                            bio = og_desc.get("content").strip()
                except Exception as e:
                    logger.debug("Pinterest profile fetch error: %s", e)

        # 7. Reddit
        elif "reddit" in plat_lower:
            profile_url = profile_url or f"https://www.reddit.com/user/{username}"
            if requests:
                try:
                    r = requests.get(f"https://www.reddit.com/user/{username}/about.json", headers=headers, timeout=12)
                    if r.status_code == 200:
                        data = r.json().get("data", {})
                        raw_icon = data.get("icon_img") or data.get("snoovatar_img")
                        if raw_icon:
                            avatar_url = raw_icon.split("?")[0]
                        name = data.get("subreddit", {}).get("title") or username
                        bio = data.get("subreddit", {}).get("public_description") or ""
                except Exception as e:
                    logger.debug("Reddit profile fetch error: %s", e)
            if not avatar_url and requests and BeautifulSoup:
                try:
                    r = requests.get(f"https://www.reddit.com/user/{username}/", headers=headers, timeout=10)
                    if r.status_code == 200:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        if og_img and og_img.get("content"):
                            avatar_url = og_img.get("content").split("?")[0]
                except Exception:
                    pass

        # 8. TikTok
        elif "tiktok" in plat_lower:
            profile_url = profile_url or f"https://www.tiktok.com/@{username}"
            client = cffi_requests if cffi_requests else requests
            kwargs = {"impersonate": "chrome124"} if cffi_requests else {}
            if client:
                try:
                    r = client.get(profile_url, headers=headers, timeout=12, **kwargs)
                    if r.status_code == 200 and BeautifulSoup:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        og_title = soup.find("meta", property="og:title")
                        og_desc = soup.find("meta", property="og:description")
                        if og_img and og_img.get("content"):
                            avatar_url = og_img.get("content")
                        if og_title and og_title.get("content"):
                            name = og_title.get("content").split("•")[0].strip()
                        if og_desc and og_desc.get("content"):
                            bio = og_desc.get("content").strip()
                except Exception as e:
                    logger.debug("TikTok profile fetch error: %s", e)

        # 9. Threads
        elif "threads" in plat_lower:
            profile_url = profile_url or f"https://www.threads.net/@{username}"
            client = cffi_requests if cffi_requests else requests
            kwargs = {"impersonate": "chrome124"} if cffi_requests else {}
            if client:
                try:
                    r = client.get(profile_url, headers=headers, timeout=12, **kwargs)
                    if r.status_code == 200 and BeautifulSoup:
                        soup = BeautifulSoup(r.text, "html.parser")
                        og_img = soup.find("meta", property="og:image")
                        og_title = soup.find("meta", property="og:title")
                        og_desc = soup.find("meta", property="og:description")
                        if og_img and og_img.get("content"):
                            avatar_url = og_img.get("content")
                        if og_title and og_title.get("content"):
                            name = og_title.get("content").split("•")[0].strip()
                        if og_desc and og_desc.get("content"):
                            bio = og_desc.get("content").strip()
                except Exception as e:
                    logger.debug("Threads profile fetch error: %s", e)

        # 10. Generic Webpage fallback
        if not avatar_url and profile_url and requests and BeautifulSoup:
            try:
                r = requests.get(profile_url, headers=headers, timeout=10)
                if r.status_code == 200:
                    soup = BeautifulSoup(r.text, "html.parser")
                    og_img = (
                        soup.find("meta", property="og:image")
                        or soup.find("meta", property="twitter:image")
                        or soup.find("link", rel="apple-touch-icon")
                    )
                    if og_img:
                        avatar_url = og_img.get("content") or og_img.get("href")
                    og_title = soup.find("meta", property="og:title") or soup.find("title")
                    if og_title:
                        name = (og_title.get("content") or og_title.text or "").strip()
            except Exception:
                pass

        if avatar_url:
            _add_candidate(avatar_url)

        if not avatar_candidates:
            raise DownloaderError(
                f"Could not retrieve profile picture for @{username} on {platform}. "
                "The account may be private, restricted, or does not exist."
            )

        # Download best working avatar candidate (preserves Referer and falls back cleanly on 403/404)
        client = cffi_requests if cffi_requests else requests
        kwargs = {"impersonate": "chrome124"} if cffi_requests else {}
        img_r = None
        chosen_url = avatar_candidates[0][0]
        last_err_detail = "no response"
        for cand_u, cand_ref in avatar_candidates:
            dl_hdrs = dict(headers)
            if cand_ref:
                dl_hdrs["Referer"] = cand_ref
            dl_hdrs["Accept"] = "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"
            try:
                resp = client.get(cand_u, headers=dl_hdrs, timeout=18, **kwargs)
                if resp.status_code == 200 and resp.content and len(resp.content) > 200:
                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "text/html" not in ctype:
                        img_r = resp
                        chosen_url = cand_u
                        break
                last_err_detail = f"status {resp.status_code}"
            except Exception as e:
                last_err_detail = str(e)
                continue

        if img_r is None:
            raise DownloaderError(f"Failed to download profile avatar from CDN ({last_err_detail}).")
        avatar_url = chosen_url

        # Determine extension from content-type or magic bytes
        c_type = (img_r.headers.get("content-type") or "").lower()
        content = img_r.content
        if "png" in c_type or content.startswith(b"\x89PNG"):
            ext = ".png"
        elif "webp" in c_type or (content.startswith(b"RIFF") and b"WEBP" in content[:16]):
            ext = ".webp"
        elif "gif" in c_type or content.startswith(b"GIF8"):
            ext = ".gif"
        else:
            ext = ".jpg"

        out_file = temp_dir / f"{username}_profile{ext}"
        with open(out_file, "wb") as f:
            f.write(content)

        valid_file = sanitize_image_file(out_file)
        if not valid_file or not valid_file.exists():
            raise DownloaderError(f"Profile picture for @{username} was invalid or could not be decoded.")

        orig_w, orig_h = 0, 0
        if Image:
            try:
                with Image.open(valid_file) as im_dim:
                    orig_w, orig_h = im_dim.size
            except Exception:
                pass

        is_low_res = bool(orig_w and orig_h and min(orig_w, orig_h) < 400)
        if is_low_res:
            # Never stretch tiny 150x150 thumbnails into blurry 1080px smears; keep clean max ~2x
            valid_file = enhance_profile_avatar(valid_file, min_dimension=min(320, max(orig_w, orig_h) * 2))
        elif min(orig_w, orig_h) < 640:
            valid_file = enhance_profile_avatar(valid_file, min_dimension=1080)
        # If >= 640px, keep exact crisp native CDN resolution untouched!

        final_w, final_h = orig_w, orig_h
        if Image:
            try:
                with Image.open(valid_file) as im_final:
                    final_w, final_h = im_final.size
            except Exception:
                pass
        mb = valid_file.stat().st_size / (1024 * 1024)

        clean_name = name.lstrip("@").strip()
        clean_username = username.lstrip("@").strip()
        if not clean_name or clean_name.lower() == clean_username.lower():
            disp_title = f"@{clean_username}"
            clean_name = f"@{clean_username}"
        else:
            disp_title = f"{clean_name} (@{clean_username})"

        return {
            "type": "photo",
            "file_path": valid_file,
            "file_paths": [valid_file],
            "dir_path": temp_dir,
            "title": disp_title,
            "name": clean_name,
            "username": clean_username,
            "platform": platform,
            "bio": bio[:300] if bio else "",
            "profile_url": profile_url or f"https://{platform.lower()}.com/{clean_username}",
            "duration": 0,
            "width": orig_w or final_w,
            "height": orig_h or final_h,
            "is_low_res": is_low_res,
            "thumbnail": avatar_url,
            "filesize_mb": mb,
            "is_profile": True,
        }

    def _download_direct_image(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """Download a direct image file (.jpg, .png, .webp, etc.)."""
        if not requests:
            return None
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }
        try:
            clean_url = url.split("?")[0]
            ext = Path(clean_url).suffix.lower()
            if ext not in IMAGE_EXTS:
                ext = ".jpg"
            fpath = temp_dir / f"image_{uuid.uuid4().hex[:8]}{ext}"
            r = requests.get(url, headers=headers, stream=True, timeout=25)
            if r.status_code == 200:
                with open(fpath, "wb") as f:
                    for chunk in r.iter_content(STREAM_CHUNK_SIZE):
                        f.write(chunk)
                valid = sanitize_image_file(fpath) or fpath
                if valid.exists() and valid.stat().st_size > 100:
                    mb = valid.stat().st_size / (1024 * 1024)
                    fname = Path(clean_url).stem.replace("-", " ").replace("_", " ") or "Image"
                    return {
                        "type": "photo",
                        "file_path": valid,
                        "file_paths": [valid],
                        "dir_path": temp_dir,
                        "title": fname.title()[:100],
                        "uploader": detect_platform(url),
                        "duration": 0,
                        "thumbnail": url,
                        "filesize_mb": mb,
                    }
        except Exception as e:
            logger.debug("Direct image download failed: %s", e)
        return None

    def _extract_webpage_article(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """Extract article/webpage title, summary, and lead image from OpenGraph metadata."""
        if not requests or not BeautifulSoup:
            return None

        # Never extract articles from media/social platforms
        host = _get_url_host(url)
        if (
            is_instagram_url(url)
            or is_reddit_url(url)
            or is_tiktok_url(url)
            or is_twitter_url(url)
            or is_pinterest_url(url)
            or is_terabox_url(url)
            or is_diskwala_url(url)
            or is_github_url(url)
            or any(host == d or host.endswith("." + d) for d in ("youtube.com", "youtu.be", "v.redd.it", "vimeo.com", "dailymotion.com"))
        ):
            return None

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            )
        }
        try:
            r = requests.get(url, headers=headers, timeout=12)
            if r.status_code == 200 and r.text:
                soup = BeautifulSoup(r.text, "html.parser")
                t_el = (
                    soup.find("meta", property="og:title")
                    or soup.find("meta", property="twitter:title")
                    or soup.find("title")
                )
                title = ""
                if t_el:
                    title = (t_el.get("content") or t_el.text or "").strip()
                if not title:
                    title = detect_platform(url) + " Article"

                d_el = (
                    soup.find("meta", property="og:description")
                    or soup.find("meta", property="twitter:description")
                    or soup.find("meta", attrs={"name": "description"})
                )
                desc = (d_el.get("content") or "").strip() if d_el else ""

                site_el = soup.find("meta", property="og:site_name")
                site_name = (site_el.get("content") or "").strip() if site_el else detect_platform(url)

                im_el = soup.find("meta", property="og:image") or soup.find("meta", property="twitter:image")
                img_url = (im_el.get("content") or "").strip() if im_el else None

                downloaded_image: Optional[Path] = None
                if img_url and img_url.startswith("http"):
                    try:
                        ext = Path(img_url.split("?")[0]).suffix.lower()
                        if ext not in IMAGE_EXTS:
                            ext = ".jpg"
                        img_path = temp_dir / f"article_{uuid.uuid4().hex[:8]}{ext}"
                        r_img = requests.get(img_url, headers=headers, timeout=15)
                        if r_img.status_code == 200 and len(r_img.content) > 1000:
                            img_path.write_bytes(r_img.content)
                            clean_img = sanitize_image_file(img_path) or img_path
                            if clean_img.exists() and clean_img.stat().st_size > 1000:
                                downloaded_image = clean_img
                    except Exception as e:
                        logger.debug("Article image fetch error: %s", e)

                mb = (downloaded_image.stat().st_size / (1024 * 1024)) if downloaded_image else 0
                return {
                    "type": "article",
                    "file_path": downloaded_image,
                    "file_paths": [downloaded_image] if downloaded_image else [],
                    "dir_path": temp_dir,
                    "title": title[:120],
                    "description": desc,
                    "source_url": url,
                    "uploader": site_name or detect_platform(url),
                    "duration": 0,
                    "thumbnail": img_url,
                    "filesize_mb": mb,
                }
        except Exception as e:
            logger.debug("Article metadata extraction failed: %s", e)
        return None

    def _download_gallery_dl(self, url: str, temp_dir: Path) -> Optional[Dict[str, Any]]:
        """Fallback extractor for image posts/galleries/carousels using gallery-dl."""
        try:
            user_gdl = Path.home() / ".local" / "bin" / "gallery-dl"
            if shutil.which("gallery-dl"):
                cmd = [shutil.which("gallery-dl"), "--dest", str(temp_dir), "--no-mtime"]
            elif user_gdl.exists():
                cmd = [str(user_gdl), "--dest", str(temp_dir), "--no-mtime"]
            else:
                cmd = [sys.executable, "-m", "gallery_dl", "--dest", str(temp_dir), "--no-mtime"]

            if getattr(config, "COOKIES_FILE", None) and self._is_valid_cookie_file(config.COOKIES_FILE):
                cmd.extend(["--cookies", str(config.COOKIES_FILE)])

            cmd.append(url)
            subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)

            all_files = sorted([f for f in temp_dir.rglob("*") if f.is_file()], key=lambda f: f.name)
            vids = [f for f in all_files if f.suffix.lower() in VIDEO_EXTS]
            raw_imgs = [f for f in all_files if f.suffix.lower() in IMAGE_EXTS]
            sanitized_imgs = []
            for img in raw_imgs:
                s = sanitize_image_file(img)
                if s:
                    sanitized_imgs.append(s)

            media_files = sorted(vids + sanitized_imgs, key=lambda f: f.name)
            if not media_files:
                return None

            uploader = detect_platform(url)
            post_title = f"{uploader} Post" if len(media_files) == 1 else f"{uploader} Album"
            return self._package_media_files(media_files, temp_dir, post_title, uploader)
        except Exception as e:
            logger.warning(f"gallery-dl error: {e}")

        return None

    def _compress_video_to_fit(self, input_path: Path, temp_dir: Path, duration: float) -> Optional[Path]:
        """
        Compress video using FFmpeg to fit under the configured maximum limit.
        Calculates optimal video & audio bitrates based on duration.
        """
        if duration <= 0:
            duration = self._get_file_duration(input_path) or 600

        if duration <= 0:
            duration = 600

        # Don't attempt to compress ultra-long videos (> 45 minutes) as quality degrades too much
        if duration > 2700:
            return None

        output_path = temp_dir / f"compressed_{input_path.stem}.mp4"

        # Target size safely under configured limit
        target_mb = 45.5 if config.MAX_FILE_SIZE_MB <= 50 else min(config.MAX_FILE_SIZE_MB - 5.0, 1950.0)
        target_size_bits = target_mb * 1024 * 1024 * 8
        total_bitrate = int(target_size_bits / duration)

        audio_bitrate = min(96000, max(48000, int(total_bitrate * 0.15)))
        video_bitrate = max(150000, total_bitrate - audio_bitrate)

        # Scale resolution down to 480p or 720p if needed to preserve visual quality
        scale_filter = "scale='min(854,iw)':-2" if video_bitrate < 650000 else "scale='min(1280,iw)':-2"

        cmd = [
            FFMPEG_EXE,
            "-y",
            "-i", str(input_path),
            "-c:v", "libx264",
            "-b:v", f"{video_bitrate}",
            "-maxrate", f"{int(video_bitrate * 1.3)}",
            "-bufsize", f"{int(video_bitrate * 2)}",
            "-vf", scale_filter,
            "-preset", "ultrafast",
            "-threads", "0",
            "-c:a", "aac",
            "-b:a", f"{audio_bitrate}",
            "-movflags", "+faststart",
            str(output_path),
        ]

        try:
            logger.info("Compressing video (%s) to fit %.0fMB (bitrate: %d bps)...", input_path.name, config.MAX_FILE_SIZE_MB, video_bitrate)
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=600)
            if output_path.exists() and output_path.stat().st_size > 0:
                compressed_size_mb = output_path.stat().st_size / (1024 * 1024)
                if compressed_size_mb <= (config.MAX_FILE_SIZE_MB - 0.5):
                    logger.info("Auto-compression succeeded: %.1f MB", compressed_size_mb)
                    return output_path
        except Exception as e:
            logger.warning("Auto-compression failed: %s", e)

        return None

    def _split_video_into_parts(
        self,
        input_path: Path,
        temp_dir: Path,
        target_part_size_mb: Optional[float] = None,
        duration: float = 0,
    ) -> List[Path]:
        """
        Split an oversized video into seamless playable segments using FFmpeg stream copy (-c copy).
        Supports videos of any size (2GB, 3GB, 5GB, 10GB+) into ~1.95 GB (or ~44 MB on Cloud) parts.
        Runs in ~2-3 seconds without re-encoding and ensures +faststart streaming.
        """
        if not input_path.exists():
            return []

        # Determine target part size safely under Telegram's upload ceiling
        if target_part_size_mb and target_part_size_mb > 0:
            limit_mb = target_part_size_mb
        elif hasattr(config, "get_max_upload_mb") and config.get_max_upload_mb() > 50.0:
            limit_mb = min(float(config.get_max_upload_mb()) - 50.0, 1950.0)
        elif config.LOCAL_BOT_API_URL and getattr(config, "MAX_FILE_SIZE_MB", 50) > 50:
            limit_mb = min(float(config.MAX_FILE_SIZE_MB) - 50.0, 1950.0)
        else:
            limit_mb = 44.0  # Ultra-safe margin strictly under Telegram Cloud 50 MiB limit

        filesize_mb = input_path.stat().st_size / (1024 * 1024)
        if filesize_mb <= limit_mb:
            return [input_path]

        if duration <= 0:
            duration = self._get_file_duration(input_path)

        if duration <= 0:
            duration = max(30.0, filesize_mb / 1.5)

        num_parts = max(2, int(math.ceil(filesize_mb / limit_mb)))
        segment_time = max(8, int((duration / num_parts) * 0.90))

        safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", input_path.stem)[:32] or "video"
        ext = input_path.suffix.lower() or ".mp4"
        split_pattern = temp_dir / f"part_%03d_{safe_stem}{ext}"
        cmd = [
            FFMPEG_EXE,
            "-y",
            "-i", str(input_path),
            "-c", "copy",
            "-map", "0",
            "-f", "segment",
            "-segment_time", str(segment_time),
            "-reset_timestamps", "1",
            "-movflags", "+faststart",
            str(split_pattern),
        ]

        try:
            logger.info("Splitting %s (%.1f MB) into ~%.0f MB parts (~%d sec segments)...", input_path.name, filesize_mb, limit_mb, segment_time)
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600)
            parts = sorted([
                p for p in temp_dir.glob(f"part_*_{safe_stem}{ext}")
                if p.is_file() and p != input_path and p.stat().st_size > 0
            ])
            if not parts:
                parts = sorted([
                    p for p in temp_dir.glob(f"part_*{ext}")
                    if p.is_file() and p != input_path and p.stat().st_size > 0
                ])

            # Guarantee single-keyframe recordings split cleanly if -c copy returned 1 oversized file
            if len(parts) <= 1 and filesize_mb > limit_mb:
                forced_seg = max(8, segment_time)
                forced_cmd = [
                    FFMPEG_EXE, "-y", "-i", str(input_path),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-force_key_frames", f"expr:gte(t,n_forced*{forced_seg})",
                    "-c:a", "aac", "-b:a", "128k",
                    "-f", "segment", "-segment_time", str(forced_seg),
                    "-reset_timestamps", "1", "-movflags", "+faststart",
                    str(split_pattern),
                ]
                subprocess.run(forced_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600)
                parts = sorted([
                    p for p in temp_dir.glob(f"part_*{ext}")
                    if p.is_file() and p != input_path and p.stat().st_size > 0
                ])

            if parts:
                # Re-split any individual part that exceeded upload ceiling due to sparse keyframes
                hard_cap_mb = max(limit_mb, 48.0 if limit_mb <= 50.0 else limit_mb + 40.0)
                final_parts: List[Path] = []
                for idx_p, part_p in enumerate(parts):
                    pm_mb = part_p.stat().st_size / (1024 * 1024)
                    if pm_mb > hard_cap_mb and part_p != input_path:
                        sub_dir = temp_dir / f"_resplit_{idx_p}"
                        sub_dir.mkdir(exist_ok=True)
                        sub_list = self._split_video_into_parts(part_p, sub_dir, target_part_size_mb=limit_mb * 0.75)
                        final_parts.extend(sub_list if len(sub_list) > 1 else [part_p])
                    else:
                        final_parts.append(part_p)
                logger.info("Successfully split video into %d parts", len(final_parts))
                return final_parts
        except Exception as e:
            logger.warning("Video splitting failed: %s", e)

        return [input_path]

    def _get_ytdlp_attempts(self, url: str) -> List[Dict[str, Any]]:
        """Build a resilient client/cookie retry ladder tailored to the target platform."""
        is_yt = is_youtube_url(url)
        has_cookies = self._is_valid_cookie_file(getattr(config, "COOKIES_FILE", None))

        if is_yt:
            attempts: List[Dict[str, Any]] = []
            if has_cookies:
                attempts.append({"use_cookies": True, "clients": None, "impersonate": False})
            # Cookie-less yt-dlp smart default (uses embedded_botguard PoTokenProvider + Deno/Node EJS)
            attempts.append({"use_cookies": False, "clients": ["mweb", "android_vr", "visionos"], "impersonate": False})
            attempts.append({"use_cookies": False, "clients": ["tv_samsung", "tv_simply", "web_embedded"], "impersonate": False})
            attempts.append({"use_cookies": False, "clients": ["visionos", "tv", "android_vr"], "impersonate": False})
            attempts.append({"use_cookies": False, "clients": ["web_safari", "tv_downgraded", "mweb"], "impersonate": True})
            return attempts

        attempts = [{"use_cookies": True, "clients": None, "impersonate": True}]
        if has_cookies:
            attempts.append({"use_cookies": False, "clients": None, "impersonate": True})
        attempts.append({"use_cookies": False, "clients": None, "impersonate": False})
        return attempts

    def _run_ytdlp_with_retries(
        self,
        url: str,
        build_opts_fn: Callable[[Dict[str, Any]], Dict[str, Any]],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[Exception]]:
        """Execute yt-dlp extraction across the platform retry ladder."""
        attempts = self._get_ytdlp_attempts(url)
        info = None
        last_err: Optional[Exception] = None

        retry_keywords = (
            "sign in",
            "bot",
            "confirm you",
            "cookie",
            "login",
            "authentication",
            "account authentication",
            "po token",
            "js challenge",
            "n challenge",
            "429",
            "400",
            "403",
            "forbidden",
            "netscape",
            "precondition check failed",
            "failed to extract any player response",
            "requested format is not available",
            "unable to download api page",
            "http error",
            "unavailable",
            "formats",
            "unboundlocalerror",
            "new_player_ytcfg",
        )

        bot_err_count = 0
        has_yt_proxy = bool(is_youtube_url(url) and getattr(config, "YOUTUBE_PROXY", "").strip())

        for att_idx, att in enumerate(attempts):
            cur_opts = build_opts_fn(att)
            try:
                with yt_dlp.YoutubeDL(cur_opts) as ydl:
                    info = ydl.extract_info(url, download=True)
                return info, None
            except Exception as err:
                last_err = err
                err_str = str(err).lower()
                is_ip_bot = any(k in err_str for k in ("sign in to confirm", "confirm you're not a bot", "confirm you\u2019re not a bot"))
                if is_ip_bot and not att.get("use_cookies") and not has_yt_proxy:
                    bot_err_count += 1
                    if bot_err_count >= 2:
                        logger.warning(
                            "YouTube IP-level bot block confirmed (%d cookie-less attempts); switching early to relay engines.",
                            bot_err_count,
                        )
                        break
                is_retryable = any(k in err_str for k in retry_keywords)
                if is_retryable and att_idx < len(attempts) - 1:
                    logger.warning(
                        "yt-dlp attempt %d/%d failed (%s); retrying with next client tier...",
                        att_idx + 1,
                        len(attempts),
                        err,
                    )
                    continue
                break

        return info, last_err

    def _download_ytdlp(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Download media using yt-dlp with optional resolution tier and modern YouTube EJS fallbacks."""
        # Safety guard: Never invoke yt-dlp directly on reddit.com (causes Account authentication is required)
        if is_reddit_url(url) and not ("v.redd.it" in url or "hlsplaylist" in url.lower()):
            reddit_res = self._download_reddit(url, temp_dir, progress_callback)
            if reddit_res:
                return reddit_res
            raise DownloaderError("Unable to extract media from this Reddit post. Please ensure the post is public and contains active video or photo media.")

        if resolution and resolution > 0:
            format_spec = (
                f"bestvideo[height<={resolution}][ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={resolution}]+bestaudio/"
                f"best[height<={resolution}]"
            )
        else:
            format_spec = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"

        hooks = self._make_ytdlp_progress_hook(progress_callback)

        def _build_opts(att: Dict[str, Any]) -> Dict[str, Any]:
            cur_opts = self._get_ydl_base_opts(
                use_cookies=att["use_cookies"],
                youtube_clients=att["clients"],
                use_impersonate=att.get("impersonate", False),
                for_audio=False,
                target_url=url,
            )
            cur_opts.update({
                "paths": {"home": temp_dir.as_posix()},
                "outtmpl": {"default": "%(id).30s.%(ext)s"},
                "format": format_spec,
                "merge_output_format": "mp4",
            })
            if hooks:
                cur_opts["progress_hooks"] = hooks
            return cur_opts

        info, ytdl_dl_err = self._run_ytdlp_with_retries(url, _build_opts)

        if ytdl_dl_err:
            # If download failed because there are no video formats (e.g. photo post or image carousel),
            # probe metadata without stream requirement and download photos/slides directly
            if requests and ("no video format" in str(ytdl_dl_err).lower() or "formats" in str(ytdl_dl_err).lower()):
                logger.info("No video formats found in yt-dlp, attempting image/carousel metadata download...")
                try:
                    opts_meta = self._get_ydl_base_opts(use_impersonate=True, target_url=url)
                    opts_meta["skip_download"] = True
                    with yt_dlp.YoutubeDL(opts_meta) as ydl_meta:
                        info = ydl_meta.extract_info(url, download=False)
                    entries = (info or {}).get("entries")
                    if entries:
                        for idx, entry in enumerate(entries[:50]):
                            img_u = entry.get("url") or entry.get("thumbnail")
                            if img_u:
                                ext = ".mp4" if entry.get("vcodec") != "none" and ".mp4" in img_u.lower() else ".jpg"
                                fpath = temp_dir / f"post_{idx}{ext}"
                                r = requests.get(img_u, timeout=25)
                                if r.status_code == 200 and r.content:
                                    fpath.write_bytes(r.content)
                    elif info and (info.get("url") or info.get("thumbnail")):
                        img_u = info.get("url") or info.get("thumbnail")
                        fpath = temp_dir / "post_photo.jpg"
                        r = requests.get(img_u, timeout=25)
                        if r.status_code == 200 and r.content:
                            fpath.write_bytes(r.content)
                except Exception:
                    pass
            if not list(temp_dir.glob("*")):
                err_lower = str(ytdl_dl_err).lower()
                if is_youtube_url(url) and any(k in err_lower for k in ("sign in", "bot", "confirm you", "po token", "cookies")):
                    raise DownloaderError(
                        "YouTube blocked unauthenticated access from this server IP across all direct and relay engines. "
                        "Upload fresh YouTube cookies via /cookies or set YOUTUBE_PROXY in environment variables."
                    )
                raise ytdl_dl_err

        files = [f for f in temp_dir.glob("*") if f.is_file()]
        if not files:
            raise DownloaderError("No file was saved during download.")

        video_files = [f for f in files if f.suffix.lower() in VIDEO_EXTS]
        image_files = [f for f in files if f.suffix.lower() in IMAGE_EXTS]
        audio_files = [f for f in files if f.suffix.lower() in AUDIO_EXTS]
        doc_files = [f for f in files if f.suffix.lower() in DOCUMENT_EXTS]

        if video_files:
            target_file = video_files[0]
            media_type = "video"
            out_files = [target_file]
        elif len(image_files) > 1:
            media_type = "album"
            target_file = image_files[0]
            out_files = image_files
        elif len(image_files) == 1:
            media_type = "photo"
            target_file = image_files[0]
            out_files = [target_file]
        elif audio_files:
            target_file = audio_files[0]
            media_type = "audio"
            out_files = [target_file]
        elif doc_files:
            target_file = doc_files[0]
            media_type = "document"
            out_files = [target_file]
        else:
            target_file = files[0]
            # Check magic bytes in case yt-dlp saved an image under an unknown extension (e.g. .unknown_video)
            sanitized_img = sanitize_image_file(target_file) if target_file.suffix.lower() not in VIDEO_EXTS else None
            if sanitized_img and sanitized_img.exists():
                target_file = sanitized_img
                media_type = "photo"
            else:
                media_type = "document" if target_file.suffix.lower() not in VIDEO_EXTS else "video"
            out_files = [target_file]

        duration = (info or {}).get("duration", 0)
        is_compressed = False
        is_split = False

        if media_type == "album":
            filesize_mb = sum(f.stat().st_size for f in out_files if f.exists()) / (1024 * 1024)
        else:
            target_file, out_files, is_compressed, is_split, filesize_mb = self._enforce_size_or_split(
                target_file,
                temp_dir,
                duration=duration,
                media_type=media_type,
                platform_label=detect_platform(url),
            )

        title = (info or {}).get("title", "Video")
        uploader = (info or {}).get("uploader") or (info or {}).get("channel", "Unknown")
        thumbnail = (info or {}).get("thumbnail")

        # Generate a video thumbnail for fast Telegram player preview
        thumb_file = None
        if media_type == "video" and target_file.exists():
            thumb_file = self._extract_video_thumbnail(target_file, temp_dir)

        width = (info or {}).get("width")
        height = (info or {}).get("height")

        return {
            "type": media_type,
            "file_path": target_file,
            "file_paths": out_files,
            "dir_path": temp_dir,
            "title": title,
            "uploader": uploader,
            "duration": duration,
            "thumbnail": thumbnail,
            "thumb_file": thumb_file,
            "width": width,
            "height": height,
            "is_compressed": is_compressed,
            "is_split": is_split,
            "filesize_mb": filesize_mb,
        }

    def _get_youtube_oembed_metadata(self, url: str) -> Dict[str, Any]:
        """Fetch public title, channel name, and thumbnail for a YouTube URL via oEmbed."""
        meta = {"title": "YouTube Video", "uploader": "YouTube", "thumbnail": None}
        if not requests:
            return meta
        try:
            r = requests.get(
                f"https://www.youtube.com/oembed?url={quote(url, safe='')}&format=json",
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=6,
            )
            if r.status_code == 200:
                data = r.json()
                if data.get("title"):
                    meta["title"] = data["title"].strip()
                if data.get("author_name"):
                    meta["uploader"] = data["author_name"].strip()
                if data.get("thumbnail_url"):
                    meta["thumbnail"] = data["thumbnail_url"]
        except Exception as e:
            logger.debug("YouTube oEmbed lookup failed: %s", e)
        return meta

    _YOUTUBE_RELAY_CACHE: Dict[str, Tuple[float, List[str]]] = {}

    def _download_youtube_thumbnail(
        self,
        thumb_url: Optional[str],
        temp_dir: Path,
        prefix: str = "yt_thumb",
    ) -> Optional[Path]:
        """Fetch and sanitize a YouTube thumbnail image for Telegram attachment."""
        if not thumb_url or not requests:
            return None
        try:
            tr = requests.get(thumb_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            if tr.status_code == 200 and tr.content:
                raw_t = temp_dir / f"{prefix}.jpg"
                raw_t.write_bytes(tr.content)
                return sanitize_image_file(raw_t) or raw_t
        except Exception:
            pass
        return None

    def _finalize_youtube_audio(
        self,
        media_path: Path,
        temp_dir: Path,
        title: str = "YouTube Audio",
        uploader: str = "YouTube",
        duration: int = 0,
        thumb_url: Optional[str] = None,
        thumb_file: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Normalize downloaded YouTube audio to 192k MP3 with metadata, artwork, and size-splitting."""
        safe_title = re.sub(r'[\\/*?:"<>|]', "", title)[:40].strip() or "youtube_audio"
        if media_path.suffix.lower() == ".mp3":
            mp3_path = media_path
        else:
            mp3_path = temp_dir / f"{safe_title}.mp3"
            cmd = [
                FFMPEG_EXE, "-y", "-i", str(media_path),
                "-vn", "-acodec", "libmp3lame", "-b:a", "192k",
                "-metadata", f"title={title}",
                "-metadata", f"artist={uploader}",
                str(mp3_path),
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600)
            media_path.unlink(missing_ok=True)
            if not mp3_path.exists() or mp3_path.stat().st_size < 500:
                raise ValueError("Converted MP3 file is empty or missing")

        resolved_dur = duration or self._get_file_duration(mp3_path)
        mp3_path, parts, _, is_split, filesize_mb = self._enforce_size_or_split(
            mp3_path,
            temp_dir,
            duration=resolved_dur,
            media_type="audio",
            platform_label="YouTube",
        )
        if not thumb_file:
            thumb_file = self._download_youtube_thumbnail(thumb_url, temp_dir)
        return {
            "type": "audio",
            "file_path": mp3_path,
            "file_paths": parts,
            "is_split": is_split,
            "thumb_file": thumb_file,
            "dir_path": temp_dir,
            "title": title,
            "uploader": uploader,
            "duration": resolved_dur,
            "filesize_mb": filesize_mb,
        }

    def _finalize_youtube_video(
        self,
        out_mp4: Path,
        temp_dir: Path,
        title: str = "YouTube Video",
        uploader: str = "YouTube",
        duration: int = 0,
        thumb_url: Optional[str] = None,
        thumb_file: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Apply size-splitting, thumbnail extraction, and build the canonical video result."""
        resolved_dur = duration or self._get_file_duration(out_mp4)
        out_mp4, parts, is_comp, is_split, filesize_mb = self._enforce_size_or_split(
            out_mp4,
            temp_dir,
            duration=resolved_dur,
            media_type="video",
            platform_label="YouTube",
        )
        if not thumb_file:
            thumb_file = self._extract_video_thumbnail(out_mp4, temp_dir)
        return {
            "type": "video",
            "file_path": out_mp4,
            "file_paths": parts,
            "dir_path": temp_dir,
            "title": title,
            "uploader": uploader,
            "duration": resolved_dur,
            "thumbnail": thumb_url,
            "thumb_file": thumb_file,
            "is_compressed": is_comp,
            "is_split": is_split,
            "filesize_mb": filesize_mb,
        }

    def _mux_video_and_audio_tracks(
        self,
        video_path: Path,
        audio_path: Path,
        out_mp4: Path,
    ) -> Path:
        """Mux separate video and audio streams cleanly into fast-start MP4."""
        audio_codec = "copy" if audio_path.suffix.lower() in (".m4a", ".mp4", ".aac") else "aac"
        cmd = [
            FFMPEG_EXE, "-y",
            "-i", str(video_path),
            "-i", str(audio_path),
            "-c:v", "copy",
            "-c:a", audio_codec,
            "-movflags", "+faststart",
            str(out_mp4),
        ]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600)
        except Exception:
            # Re-encode video to H.264/AAC if container copy (e.g., VP9 in MP4) fails
            fallback_cmd = [
                FFMPEG_EXE, "-y",
                "-i", str(video_path),
                "-i", str(audio_path),
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                str(out_mp4),
            ]
            subprocess.run(fallback_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600)
        finally:
            video_path.unlink(missing_ok=True)
            audio_path.unlink(missing_ok=True)
        return out_mp4

    def _download_proxied_media_url(
        self,
        stream_url: str,
        out_path: Path,
        origin_url: str,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> bool:
        """
        Download a stream via a Piped/Invidious proxy with browser Origin/Referer headers
        and automatic chunked Range fallback when proxies reject un-ranged GETs.
        """
        if not requests or not stream_url:
            return False

        origin_clean = origin_url.rstrip("/")
        base_headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
            "Origin": origin_clean,
            "Referer": origin_clean + "/",
            "Accept": "*/*",
        }

        try:
            with requests.get(stream_url, headers=base_headers, stream=True, timeout=300) as resp:
                if resp.status_code in (200, 206):
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if "text/html" in ctype or "application/json" in ctype:
                        return False
                    total = int(resp.headers.get("Content-Length", 0) or 0)
                    downloaded = 0
                    last_t = time.time()
                    last_bytes = 0
                    with open(out_path, "wb") as f:
                        for chunk in resp.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                            if not chunk:
                                continue
                            f.write(chunk)
                            downloaded += len(chunk)
                            cur_t = time.time()
                            if progress_callback and (cur_t - last_t >= 1.5 or (total and downloaded >= total)):
                                elapsed = cur_t - last_t
                                speed = (downloaded - last_bytes) / elapsed if elapsed > 0 else 0
                                pct = (downloaded / total * 100) if total > 0 else 0
                                rem = (total - downloaded) if total > 0 else 0
                                eta = rem / speed if speed > 0 else 0
                                last_t = cur_t
                                last_bytes = downloaded
                                progress_callback({"percent": pct, "downloaded": downloaded, "total": total, "speed": speed, "eta": eta})
                    if out_path.exists() and out_path.stat().st_size >= 1000:
                        return True
                    out_path.unlink(missing_ok=True)
                    return False
                if resp.status_code not in (403, 416):
                    return False
        except Exception as e:
            logger.debug("Direct proxied stream failed on %s: %s", stream_url[:80], e)
            out_path.unlink(missing_ok=True)

        if cffi_requests:
            try:
                cr = cffi_requests.get(stream_url, headers=base_headers, impersonate="chrome124", timeout=60)
                ctype = (cr.headers.get("Content-Type") or "").lower()
                if cr.status_code in (200, 206) and cr.content and "text/html" not in ctype and "application/json" not in ctype:
                    out_path.write_bytes(cr.content)
                    if out_path.stat().st_size >= 1000:
                        return True
                    out_path.unlink(missing_ok=True)
            except Exception:
                out_path.unlink(missing_ok=True)

        # Chunked HTTP Range fallback (many Piped/Invidious proxies return 206 only with explicit Range)
        chunk_span = 4 * 1024 * 1024  # 4 MB per range slice
        offset = 0
        total_size = 0
        try:
            with open(out_path, "wb") as f:
                for _ in range(2500):
                    hdrs = dict(base_headers)
                    hdrs["Range"] = f"bytes={offset}-{offset + chunk_span - 1}"
                    with requests.get(stream_url, headers=hdrs, stream=True, timeout=45) as resp:
                        if resp.status_code not in (200, 206):
                            break
                        ctype = (resp.headers.get("Content-Type") or "").lower()
                        if "text/html" in ctype or "application/json" in ctype:
                            break
                        cr = resp.headers.get("Content-Range", "")
                        if "/" in cr:
                            tail = cr.split("/")[-1].strip()
                            if tail.isdigit():
                                total_size = int(tail)
                        got = 0
                        for part in resp.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                            if not part:
                                continue
                            f.write(part)
                            got += len(part)
                            offset += len(part)
                        if progress_callback and total_size > 0:
                            progress_callback({
                                "percent": min(100.0, offset / total_size * 100),
                                "downloaded": offset,
                                "total": total_size,
                                "speed": 0,
                                "eta": 0,
                            })
                        if got == 0 or resp.status_code == 200:
                            break
                        if total_size > 0 and offset >= total_size:
                            break
                        if got < chunk_span:
                            break
            if out_path.exists() and out_path.stat().st_size >= 1000:
                return True
        except Exception as e:
            logger.debug("Chunked Range download failed on %s: %s", stream_url[:80], e)
        out_path.unlink(missing_ok=True)
        return False

    def _get_piped_instances(self) -> List[str]:
        """Return prioritized Piped API endpoints (custom + vetted + live TeamPiped instances)."""
        instances: List[str] = []
        custom = getattr(config, "PIPED_API_URL", "").strip()
        if custom:
            instances.append(custom.rstrip("/"))
        vetted = [
            "https://api.piped.private.coffee",
            "https://pipedapi.ducks.party",
        ]
        dead_piped = {"https://api.piped.yt", "https://piped-api.codespace.cz", "https://pipedapi.kavin.rocks"}
        now = time.time()
        cached = self._YOUTUBE_RELAY_CACHE.get("piped")
        if cached and now - cached[0] < 1800:
            discovered = cached[1]
        else:
            discovered: List[str] = []
            if requests:
                try:
                    resp = requests.get(
                        "https://raw.githubusercontent.com/TeamPiped/documentation/main/content/docs/public-instances/index.md",
                        timeout=6,
                    )
                    if resp.status_code == 200:
                        found = re.findall(r"https://[a-zA-Z0-9.-]*piped[a-zA-Z0-9.-]*", resp.text)
                        for u in found:
                            cu = u.rstrip("/")
                            if cu not in dead_piped and ("api" in cu.lower() or "private.coffee" in cu.lower()) and cu not in discovered:
                                discovered.append(cu)
                except Exception:
                    pass
            self._YOUTUBE_RELAY_CACHE["piped"] = (now, discovered[:12])

        seen = set()
        merged: List[str] = []
        for u in instances + vetted + discovered:
            norm = u.rstrip("/")
            if norm and norm not in seen:
                seen.add(norm)
                merged.append(norm)
        return merged[:4]

    def _get_invidious_instances(self) -> List[str]:
        """Return prioritized Invidious API endpoints with healthy dynamic discovery."""
        instances: List[str] = []
        custom = getattr(config, "INVIDIOUS_API_URL", "").strip()
        if custom:
            instances.append(custom.rstrip("/"))

        now = time.time()
        cached = self._YOUTUBE_RELAY_CACHE.get("invidious")
        if cached and now - cached[0] < 1800:
            discovered = cached[1]
        else:
            discovered: List[str] = []
            if requests:
                try:
                    r = requests.get("https://api.invidious.io/instances.json?sort_by=health", timeout=6)
                    if r.status_code == 200:
                        for item in r.json():
                            if (
                                isinstance(item, list)
                                and len(item) > 1
                                and isinstance(item[1], dict)
                                and item[1].get("api")
                                and item[1].get("type") == "https"
                            ):
                                uri = (item[1].get("uri") or f"https://{item[0]}").rstrip("/")
                                if not any(uri.endswith(bad) for bad in (".onion", ".ygg", ".i2p")) and uri not in discovered:
                                    discovered.append(uri)
                except Exception:
                    pass
            self._YOUTUBE_RELAY_CACHE["invidious"] = (now, discovered[:8])

        vetted = [
            "https://yt.chocolatemoo53.com",
            "https://yewtu.be",
            "https://inv.nadeko.net",
        ]
        seen = set()
        merged: List[str] = []
        for u in instances + vetted + discovered:
            norm = u.rstrip("/")
            if norm and norm not in seen:
                seen.add(norm)
                merged.append(norm)
        return merged[:6]

    def _download_youtube_cobalt(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        audio_only: bool = False,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Fallback YouTube downloader via Cobalt API when YouTube blocks datacenter/server IPs.
        Supports both high-quality MP4 video and 192k MP3 audio with oEmbed metadata & artwork.
        """
        if not requests:
            return None

        instances: List[str] = []
        custom_cobalt = getattr(config, "COBALT_API_URL", "").strip()
        if custom_cobalt:
            instances.append(custom_cobalt if custom_cobalt.endswith("/") else custom_cobalt + "/")
        instances.append("https://cobaltapi.cjs.nz/")

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "UniversalMediaDownloader/1.0",
        }
        api_key = getattr(config, "COBALT_API_KEY", "").strip()
        if api_key:
            headers["Authorization"] = f"Api-Key {api_key}"

        meta = self._get_youtube_oembed_metadata(url)
        qualities = ["audio"] if audio_only else (
            [str(resolution), "720"] if (resolution and resolution > 0) else ["max", "1080", "720"]
        )

        for inst in instances:
            for qual in qualities:
                try:
                    payload: Dict[str, Any] = {"url": url}
                    if audio_only:
                        payload.update({"downloadMode": "audio", "audioFormat": "mp3"})
                    else:
                        payload["videoQuality"] = qual

                    resp = requests.post(inst, json=payload, headers=headers, timeout=18)
                    if resp.status_code != 200:
                        logger.debug("Cobalt YouTube %s (%s) returned status %s", inst, qual, resp.status_code)
                        if resp.status_code in (401, 403, 429):
                            break
                        continue
                    data = resp.json()
                    status = data.get("status")
                    dl_url = data.get("url")
                    if status not in ("redirect", "tunnel") or not dl_url:
                        continue

                    raw_name = data.get("filename") or ("youtube_audio.mp3" if audio_only else "youtube_video.mp4")
                    safe_name = re.sub(r'[\\/*?:"<>|]', "", raw_name).strip()
                    if audio_only and not safe_name.lower().endswith(".mp3"):
                        safe_name = f"{Path(safe_name).stem or 'youtube_audio'}.mp3"
                    elif not audio_only and Path(safe_name).suffix.lower() not in VIDEO_EXTS:
                        safe_name = f"{Path(safe_name).stem or 'youtube_video'}.mp4"

                    out_path = temp_dir / safe_name
                    self._stream_download_file(
                        dl_url,
                        out_path,
                        {"User-Agent": "Mozilla/5.0"},
                        progress_callback=progress_callback,
                        timeout=90,
                    )
                    if not out_path.exists() or out_path.stat().st_size < 1000:
                        out_path.unlink(missing_ok=True)
                        continue

                    if audio_only:
                        return self._finalize_youtube_audio(
                            out_path,
                            temp_dir,
                            title=meta["title"],
                            uploader=meta["uploader"],
                            thumb_url=meta.get("thumbnail"),
                        )
                    return self._finalize_youtube_video(
                        out_path,
                        temp_dir,
                        title=meta["title"],
                        uploader=meta["uploader"],
                        thumb_url=meta.get("thumbnail"),
                    )
                except DownloaderError:
                    raise
                except Exception as e:
                    logger.debug("Cobalt YouTube fallback failed on %s (%s): %s", inst, qual, e)
                    continue

        return None

    def _download_youtube_piped(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        audio_only: bool = False,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Independent federated YouTube engine via Piped API instances.
        Piped servers extract and proxy streams from their own IPs, bypassing cloud IP blocks.
        """
        if not requests:
            return None
        vid = extract_youtube_video_id(url)
        if not vid:
            return None

        for base in self._get_piped_instances():
            try:
                r = requests.get(
                    f"{base}/streams/{vid}",
                    headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
                    timeout=5,
                )
                if r.status_code != 200:
                    continue
                data = r.json()
                title = (data.get("title") or "YouTube Video").strip()
                uploader = (data.get("uploader") or "YouTube").strip()
                duration = int(data.get("duration") or 0)
                thumb_url = data.get("thumbnailUrl")
                video_streams = [s for s in (data.get("videoStreams") or []) if isinstance(s, dict) and s.get("url")]
                audio_streams = [s for s in (data.get("audioStreams") or []) if isinstance(s, dict) and s.get("url")]

                def _height_val(s: Dict[str, Any]) -> int:
                    if isinstance(s.get("height"), int) and s["height"] > 0:
                        return s["height"]
                    m = re.search(r"(\d+)p", str(s.get("quality") or ""))
                    return int(m.group(1)) if m else 0

                if audio_only:
                    sorted_aud = sorted(
                        audio_streams,
                        key=lambda s: (1 if "mp4" in str(s.get("mimeType") or "").lower() else 0, int(s.get("bitrate") or 0)),
                        reverse=True,
                    )
                    for a_item in sorted_aud:
                        ext = ".m4a" if "mp4" in str(a_item.get("mimeType") or "").lower() else ".webm"
                        raw_aud = temp_dir / f"piped_aud_{vid}{ext}"
                        if self._download_proxied_media_url(a_item["url"], raw_aud, base, progress_callback):
                            return self._finalize_youtube_audio(
                                raw_aud, temp_dir, title=title, uploader=uploader, duration=duration, thumb_url=thumb_url
                            )
                    # Fallback to lowest-res progressive MP4 stream and extract MP3 via FFmpeg
                    muxed_mp4 = [
                        s for s in video_streams
                        if not s.get("videoOnly") and "mp4" in str(s.get("mimeType") or "").lower()
                    ]
                    muxed_mp4.sort(key=_height_val)
                    for v_item in muxed_mp4:
                        raw_mp4 = temp_dir / f"piped_prog_{vid}.mp4"
                        if self._download_proxied_media_url(v_item["url"], raw_mp4, base, progress_callback):
                            return self._finalize_youtube_audio(
                                raw_mp4, temp_dir, title=title, uploader=uploader, duration=duration, thumb_url=thumb_url
                            )
                    continue

                # Video mode: filter adaptive/progressive streams matching requested resolution
                cap = resolution if (resolution and resolution > 0) else 9999
                adaptive_mp4 = [
                    s for s in video_streams
                    if s.get("videoOnly") and "mp4" in str(s.get("mimeType") or "").lower() and 0 < _height_val(s) <= cap
                ]
                adaptive_mp4.sort(key=_height_val, reverse=True)
                sorted_aud = sorted(
                    audio_streams,
                    key=lambda s: (1 if "mp4" in str(s.get("mimeType") or "").lower() else 0, int(s.get("bitrate") or 0)),
                    reverse=True,
                )

                if adaptive_mp4 and sorted_aud:
                    v_item = adaptive_mp4[0]
                    a_item = sorted_aud[0]
                    v_raw = temp_dir / f"piped_v_{vid}.mp4"
                    a_ext = ".m4a" if "mp4" in str(a_item.get("mimeType") or "").lower() else ".webm"
                    a_raw = temp_dir / f"piped_a_{vid}{a_ext}"
                    if self._download_proxied_media_url(v_item["url"], v_raw, base, progress_callback) and \
                       self._download_proxied_media_url(a_item["url"], a_raw, base):
                        out_mp4 = temp_dir / f"yt_{vid}.mp4"
                        self._mux_video_and_audio_tracks(v_raw, a_raw, out_mp4)
                        if out_mp4.exists() and out_mp4.stat().st_size >= 1000:
                            return self._finalize_youtube_video(
                                out_mp4, temp_dir, title=title, uploader=uploader, duration=duration, thumb_url=thumb_url
                            )
                    v_raw.unlink(missing_ok=True)
                    a_raw.unlink(missing_ok=True)

                # Progressive MP4 streams (includes Odysee/LBRY MP4 mirror when present)
                prog_mp4 = [
                    s for s in video_streams
                    if not s.get("videoOnly") and "mp4" in str(s.get("mimeType") or "").lower()
                ]
                within_cap = [s for s in prog_mp4 if _height_val(s) == 0 or _height_val(s) <= cap]
                candidates = within_cap or prog_mp4
                candidates.sort(key=lambda s: (_height_val(s), 0 if "odycdn" in s["url"] else 1), reverse=True)
                for p_item in candidates:
                    out_mp4 = temp_dir / f"yt_{vid}.mp4"
                    if self._download_proxied_media_url(p_item["url"], out_mp4, base, progress_callback):
                        return self._finalize_youtube_video(
                            out_mp4, temp_dir, title=title, uploader=uploader, duration=duration, thumb_url=thumb_url
                        )
            except DownloaderError:
                raise
            except Exception as e:
                logger.debug("Piped YouTube fallback failed on %s: %s", base, e)
                continue

        return None

    def _download_youtube_invidious(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        audio_only: bool = False,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Independent federated YouTube engine via Invidious API (local=true stream proxying).
        All media bytes proxy through the Invidious host rather than the bot server IP.
        """
        if not requests:
            return None
        vid = extract_youtube_video_id(url)
        if not vid:
            return None

        def _abs_url(base: str, raw_u: str) -> str:
            if not raw_u:
                return ""
            if raw_u.startswith("/"):
                return base.rstrip("/") + raw_u
            return raw_u

        def _res_num(fmt: Dict[str, Any]) -> int:
            m = re.search(r"(\d+)p", str(fmt.get("qualityLabel") or fmt.get("quality") or ""))
            return int(m.group(1)) if m else 0

        for base in self._get_invidious_instances():
            try:
                inv_url = f"{base}/api/v1/videos/{vid}?local=true"
                r = requests.get(
                    inv_url,
                    headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
                    timeout=6,
                )
                if r.status_code != 200 and cffi_requests:
                    try:
                        r = cffi_requests.get(inv_url, headers={"Accept": "application/json"}, impersonate="chrome124", timeout=6)
                    except Exception:
                        pass
                if r.status_code != 200:
                    continue
                data = r.json()
                title = (data.get("title") or "YouTube Video").strip()
                uploader = (data.get("author") or "YouTube").strip()
                duration = int(data.get("lengthSeconds") or 0)
                thumbs = data.get("videoThumbnails") or []
                thumb_url = thumbs[0].get("url") if thumbs and isinstance(thumbs[0], dict) else None

                adaptive = [f for f in (data.get("adaptiveFormats") or []) if isinstance(f, dict) and f.get("url")]
                prog = [f for f in (data.get("formatStreams") or []) if isinstance(f, dict) and f.get("url")]

                aud_tracks = sorted(
                    [f for f in adaptive if "audio/" in str(f.get("type") or "").lower()],
                    key=lambda f: (1 if "audio/mp4" in str(f.get("type") or "").lower() else 0, int(f.get("bitrate") or 0)),
                    reverse=True,
                )

                if audio_only:
                    for a_item in aud_tracks:
                        ext = ".m4a" if "mp4" in str(a_item.get("type") or "").lower() else ".webm"
                        raw_aud = temp_dir / f"inv_aud_{vid}{ext}"
                        if self._download_proxied_media_url(_abs_url(base, a_item["url"]), raw_aud, base, progress_callback):
                            return self._finalize_youtube_audio(
                                raw_aud, temp_dir, title=title, uploader=uploader, duration=duration, thumb_url=thumb_url
                            )
                    for p_item in sorted(prog, key=_res_num):
                        raw_prog = temp_dir / f"inv_prog_{vid}.mp4"
                        if self._download_proxied_media_url(_abs_url(base, p_item["url"]), raw_prog, base, progress_callback):
                            return self._finalize_youtube_audio(
                                raw_prog, temp_dir, title=title, uploader=uploader, duration=duration, thumb_url=thumb_url
                            )
                    continue

                cap = resolution if (resolution and resolution > 0) else 9999
                vid_tracks = [
                    f for f in adaptive
                    if ("video/mp4" in str(f.get("type") or "").lower() or "video/webm" in str(f.get("type") or "").lower())
                    and 0 < _res_num(f) <= cap
                ]
                vid_tracks.sort(
                    key=lambda f: (
                        _res_num(f),
                        1 if "avc1" in str(f.get("type") or "").lower() else 0,
                        1 if "video/mp4" in str(f.get("type") or "").lower() else 0,
                    ),
                    reverse=True,
                )

                if vid_tracks and aud_tracks:
                    v_item = vid_tracks[0]
                    v_ext = ".webm" if "video/webm" in str(v_item.get("type") or "").lower() else ".mp4"
                    v_raw = temp_dir / f"inv_v_{vid}{v_ext}"
                    a_item = aud_tracks[0]
                    a_ext = ".m4a" if "mp4" in str(a_item.get("type") or "").lower() else ".webm"
                    a_raw = temp_dir / f"inv_a_{vid}{a_ext}"
                    if self._download_proxied_media_url(_abs_url(base, v_item["url"]), v_raw, base, progress_callback) and \
                       self._download_proxied_media_url(_abs_url(base, a_item["url"]), a_raw, base):
                        out_mp4 = temp_dir / f"yt_{vid}.mp4"
                        self._mux_video_and_audio_tracks(v_raw, a_raw, out_mp4)
                        if out_mp4.exists() and out_mp4.stat().st_size >= 1000:
                            return self._finalize_youtube_video(
                                out_mp4, temp_dir, title=title, uploader=uploader, duration=duration, thumb_url=thumb_url
                            )
                    v_raw.unlink(missing_ok=True)
                    a_raw.unlink(missing_ok=True)

                prog_mp4 = sorted(
                    [f for f in prog if "mp4" in str(f.get("type") or "").lower() and (_res_num(f) == 0 or _res_num(f) <= cap)],
                    key=_res_num,
                    reverse=True,
                )
                for p_item in prog_mp4:
                    out_mp4 = temp_dir / f"yt_{vid}.mp4"
                    if self._download_proxied_media_url(_abs_url(base, p_item["url"]), out_mp4, base, progress_callback):
                        return self._finalize_youtube_video(
                            out_mp4, temp_dir, title=title, uploader=uploader, duration=duration, thumb_url=thumb_url
                        )
            except DownloaderError:
                raise
            except Exception as e:
                logger.debug("Invidious YouTube fallback failed on %s: %s", base, e)
                continue

        return None

    def _download_youtube_pytubefix(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        audio_only: bool = False,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Independent YouTube engine powered by pytubefix with automated Node BotGuard PO-token verifier.
        Serves as a completely separate technology stack from yt-dlp.
        """
        if not PytubeYouTube:
            return None

        vid = extract_youtube_video_id(url) or "dQw4w9WgXcQ"
        yt_proxy = getattr(config, "YOUTUBE_PROXY", "").strip()
        proxies = {"http": yt_proxy, "https": yt_proxy} if yt_proxy else None

        def _auto_po_token_verifier() -> Tuple[str, str]:
            visitor_data = ""
            if requests:
                try:
                    resp = requests.get("https://www.youtube.com/", headers={"User-Agent": "Mozilla/5.0"}, proxies=proxies, timeout=8)
                    m = re.search(r'"VISITOR_DATA"\s*:\s*"([^"]+)"', resp.text)
                    if m:
                        visitor_data = m.group(1)
                except Exception:
                    pass
            try:
                from pytubefix.botGuard import bot_guard
                po_token = bot_guard.generate_po_token(visitor_data or vid)
            except Exception:
                po_token = ""
            return visitor_data, po_token

        po_required_clients = {"WEB", "WEB_EMBED", "WEB_MUSIC", "WEB_SAFARI", "MWEB", "ANDROID"}
        clients_to_try = ["VISION_OS", "ANDROID_VR", "IOS", "TV_SIMPLY", "MWEB", "WEB_EMBED", "WEB"] if yt_proxy else ["VISION_OS", "ANDROID_VR", "IOS", "TV_SIMPLY"]
        bot_fail_count = 0

        for client in clients_to_try:
            try:
                def _on_prog(stream, chunk, bytes_remaining):
                    if progress_callback and stream and stream.filesize:
                        total = stream.filesize
                        downloaded = max(0, total - bytes_remaining)
                        progress_callback({
                            "percent": (downloaded / total * 100) if total else 0,
                            "downloaded": downloaded,
                            "total": total,
                            "speed": 0,
                            "eta": 0,
                        })

                kwargs: Dict[str, Any] = {
                    "client": client,
                    "on_progress_callback": _on_prog if progress_callback else None,
                    "allow_oauth_cache": False,
                }
                if proxies:
                    kwargs["proxies"] = proxies
                if client in po_required_clients:
                    kwargs["use_po_token"] = True
                    kwargs["po_token_verifier"] = _auto_po_token_verifier

                yt = PytubeYouTube(url, **kwargs)
                title = yt.title or "YouTube Video"
                author = yt.author or "YouTube"
                duration = int(yt.length or 0)
                thumb_url = yt.thumbnail_url

                if audio_only:
                    a_stream = yt.streams.get_audio_only()
                    if not a_stream:
                        continue
                    raw_aud = Path(a_stream.download(output_path=str(temp_dir), filename="pytube_raw_aud"))
                    return self._finalize_youtube_audio(
                        raw_aud, temp_dir, title=title, uploader=author, duration=duration, thumb_url=thumb_url
                    )

                v_streams = yt.streams.filter(adaptive=True, file_extension="mp4", only_video=True)
                if resolution and resolution > 0:
                    filtered = [s for s in v_streams if s.resolution and int(str(s.resolution).rstrip("p")) <= resolution]
                    v_stream = max(filtered, key=lambda s: int(str(s.resolution).rstrip("p"))) if filtered else v_streams.order_by("resolution").desc().first()
                else:
                    v_stream = v_streams.order_by("resolution").desc().first()

                a_stream = yt.streams.filter(only_audio=True).order_by("abr").desc().first()
                out_mp4 = temp_dir / f"yt_{yt.video_id}.mp4"

                if v_stream and a_stream:
                    v_path = Path(v_stream.download(output_path=str(temp_dir), filename="pytube_v.mp4"))
                    a_path = Path(a_stream.download(output_path=str(temp_dir), filename="pytube_a"))
                    self._mux_video_and_audio_tracks(v_path, a_path, out_mp4)
                else:
                    prog_stream = yt.streams.filter(progressive=True, file_extension="mp4").order_by("resolution").desc().first()
                    if not prog_stream:
                        continue
                    out_mp4 = Path(prog_stream.download(output_path=str(temp_dir), filename=f"yt_{yt.video_id}.mp4"))

                if not out_mp4.exists() or out_mp4.stat().st_size < 1000:
                    continue

                return self._finalize_youtube_video(
                    out_mp4, temp_dir, title=title, uploader=author, duration=duration, thumb_url=thumb_url
                )
            except DownloaderError:
                raise
            except Exception as e:
                logger.debug("pytubefix client %s failed for %s: %s", client, url, e)
                if not yt_proxy and any(k in str(e).lower() for k in ("bot", "sign in", "confirm")):
                    bot_fail_count += 1
                    if bot_fail_count >= 2:
                        break
                continue

        return None

    def _download_youtube_fallbacks(
        self,
        url: str,
        temp_dir: Path,
        resolution: Optional[int] = None,
        audio_only: bool = False,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Run multi-technology YouTube fallback ladder:
        - When YOUTUBE_PROXY is set: pytubefix (proxy) -> Invidious -> Cobalt -> Piped.
        - When no proxy is set (direct IP flagged by YouTube): Invidious -> Cobalt -> Piped -> pytubefix.
        """
        if getattr(config, "YOUTUBE_PROXY", "").strip():
            ladder = (
                self._download_youtube_pytubefix,
                self._download_youtube_invidious,
                self._download_youtube_cobalt,
                self._download_youtube_piped,
            )
        else:
            ladder = (
                self._download_youtube_invidious,
                self._download_youtube_cobalt,
                self._download_youtube_piped,
                self._download_youtube_pytubefix,
            )

        for engine_fn in ladder:
            res = engine_fn(
                url,
                temp_dir,
                resolution=resolution,
                audio_only=audio_only,
                progress_callback=progress_callback,
            )
            if res:
                return res
        return None

    async def download_media(
        self,
        url: str,
        resolution: Optional[int] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Main media downloader entrypoint.
        Routes to specialized extractors (Profile, GitHub, TeraBox, DiskWala, Twitter, TikTok,
        Instagram, Reddit) and universal yt-dlp + gallery-dl fallbacks.
        """
        temp_dir = Path(tempfile.mkdtemp(dir=str(self.download_dir)))

        # Normalize platform URLs upfront
        if is_youtube_url(url):
            url = normalize_youtube_url(url)
        elif is_pinterest_url(url):
            url = resolve_pinterest_url(url)
        elif is_reddit_url(url):
            url = resolve_reddit_url(url)

        try:
            # Profile & Avatar links
            if is_profile_url(url):
                parsed = parse_profile_input(url)
                if parsed:
                    plat, u_name, c_url = parsed
                    return await asyncio.to_thread(self._download_profile_avatar, plat, u_name, c_url or url, temp_dir)

            # Direct image links (.jpg, .png, .webp, i.redd.it, imgur, etc.)
            clean_u = url.split("?")[0].lower()
            host = _get_url_host(url)
            if any(clean_u.endswith(ext) for ext in IMAGE_EXTS) or any(host == h or host.endswith("." + h) for h in ("i.redd.it", "preview.redd.it", "i.imgur.com", "i.ibb.co")):
                img_res = await asyncio.to_thread(self._download_direct_image, url, temp_dir)
                if img_res:
                    return img_res

            # 0. Specialized GitHub Downloader
            if is_github_url(url):
                return await asyncio.to_thread(self._download_github, url, temp_dir, progress_callback)

            # 1. Specialized TeraBox Downloader
            if is_terabox_url(url):
                return await asyncio.to_thread(self._download_terabox, url, temp_dir, progress_callback)

            # 2. Specialized DiskWala Downloader
            if is_diskwala_url(url):
                return await asyncio.to_thread(self._download_diskwala, url, temp_dir, progress_callback)

            # 3. Specialized Twitter / X Downloader
            if is_twitter_url(url):
                try:
                    tw_res = await asyncio.to_thread(self._download_twitter, url, temp_dir)
                    if tw_res:
                        return tw_res
                except DownloaderError:
                    raise
                except Exception as e:
                    logger.warning(f"Twitter engine error, trying fallback: {e}")

            # 4. Specialized TikTok Downloader
            if is_tiktok_url(url):
                try:
                    tt_res = await asyncio.to_thread(self._download_tiktok, url, temp_dir, progress_callback)
                    if tt_res:
                        return tt_res
                except DownloaderError:
                    raise
                except Exception as e:
                    logger.warning(f"TikTok direct engine error, trying fallback: {e}")

            # 5. Specialized Instagram Downloader
            if is_instagram_url(url):
                try:
                    ig_res = await asyncio.to_thread(self._download_instagram, url, temp_dir)
                    if ig_res:
                        return ig_res
                except DownloaderError:
                    raise
                except Exception as e:
                    logger.warning(f"Instagram engine error, trying fallback: {e}")

            # 6. Specialized Reddit Downloader
            if is_reddit_url(url):
                try:
                    red_res = await asyncio.to_thread(self._download_reddit, url, temp_dir, progress_callback)
                    if red_res:
                        return red_res
                except DownloaderError:
                    raise
                except Exception as e:
                    logger.warning(f"Reddit specialized extractor error: {e}")

                raise DownloaderError(
                    "Unable to extract media from this Reddit post. Please ensure the link is public and contains downloadable video or image media."
                )

            # 6.5. Direct article extraction for news and editorial articles
            if detect_link_type(url) == "article":
                art_res = await asyncio.to_thread(self._extract_webpage_article, url, temp_dir)
                if art_res:
                    return art_res

            # 7. Main yt-dlp download (handles YouTube, Facebook, Vimeo, Pinterest video, etc.)
            try:
                return await asyncio.to_thread(self._download_ytdlp, url, temp_dir, resolution, progress_callback)
            except DownloaderError as dl_err:
                if is_youtube_url(url):
                    logger.info(f"YouTube yt-dlp failed ({dl_err}); trying pytubefix + Cobalt fallbacks...")
                    fb_res = await asyncio.to_thread(
                        self._download_youtube_fallbacks, url, temp_dir, resolution, False, progress_callback
                    )
                    if fb_res:
                        return fb_res
                raise
            except Exception as ytdl_err:
                logger.info(f"yt-dlp attempt failed for {url}: {ytdl_err}")

                if is_youtube_url(url):
                    fb_res = await asyncio.to_thread(
                        self._download_youtube_fallbacks, url, temp_dir, resolution, False, progress_callback
                    )
                    if fb_res:
                        return fb_res

                if is_pinterest_url(url) and Pinterest:
                    try:
                        return await asyncio.to_thread(self._download_pinterest, url, temp_dir)
                    except Exception as pin_err:
                        logger.warning(f"Pinterest fallback error: {pin_err}")

                gdl_res = await asyncio.to_thread(self._download_gallery_dl, url, temp_dir)
                if gdl_res:
                    return gdl_res

                if detect_link_type(url) == "article":
                    art_res = await asyncio.to_thread(self._extract_webpage_article, url, temp_dir)
                    if art_res:
                        return art_res

                if is_instagram_url(url):
                    raise DownloaderError(
                        "Instagram requires authentication or an active session to access this post. "
                        "Please export your cookies using the 'Get cookies.txt LOCALLY' browser extension "
                        "and upload them using /cookies, or configure INSTAGRAM_COOKIES in .env."
                    )

                raise DownloaderError(f"Download failed: {ytdl_err}")

        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise

    async def download_audio(
        self,
        url: str,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """
        Download audio as 192k MP3 with embedded metadata & official album art.
        """
        if is_youtube_url(url):
            url = normalize_youtube_url(url)
        elif is_pinterest_url(url):
            url = resolve_pinterest_url(url)
        elif is_reddit_url(url):
            url = resolve_reddit_url(url)

        temp_dir = Path(tempfile.mkdtemp(dir=str(self.download_dir)))

        # Specialized TikTok direct audio extraction (bypasses ISP blocks)
        if is_tiktok_url(url):
            try:
                tt_audio = await asyncio.to_thread(self._download_tiktok_audio, url, temp_dir, progress_callback)
                if tt_audio:
                    return tt_audio
            except Exception as e:
                logger.warning(f"TikTok direct audio extraction error: {e}")

        # Specialized Reddit direct audio extraction
        if is_reddit_url(url):
            try:
                red_audio = await asyncio.to_thread(self._download_reddit_audio, url, temp_dir, progress_callback)
                if red_audio:
                    return red_audio
            except DownloaderError:
                raise
            except Exception as e:
                logger.warning(f"Reddit direct audio extraction error: {e}")
            raise DownloaderError(
                "Unable to extract audio from this Reddit post. Please ensure the post contains an active video with sound."
            )

        hooks = self._make_ytdlp_progress_hook(progress_callback)

        def _build_audio_opts(att: Dict[str, Any]) -> Dict[str, Any]:
            cur_opts = self._get_ydl_base_opts(
                use_cookies=att["use_cookies"],
                youtube_clients=att["clients"],
                use_impersonate=att.get("impersonate", False),
                for_audio=True,
                target_url=url,
            )
            cur_opts.update({
                "paths": {"home": temp_dir.as_posix()},
                "outtmpl": {"default": "%(id).30s.%(ext)s"},
                "format": "bestaudio/best",
                "writethumbnail": True,
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    },
                    {
                        "key": "FFmpegMetadata",
                        "add_metadata": True,
                    },
                ],
            })
            if hooks:
                cur_opts["progress_hooks"] = hooks
            return cur_opts

        info, err = await asyncio.to_thread(self._run_ytdlp_with_retries, url, _build_audio_opts)
        if err:
            if is_youtube_url(url):
                logger.info(f"YouTube yt-dlp audio failed ({err}); trying pytubefix + Cobalt fallbacks...")
                try:
                    fb_aud = await asyncio.to_thread(
                        self._download_youtube_fallbacks, url, temp_dir, None, True, progress_callback
                    )
                    if fb_aud:
                        return fb_aud
                except DownloaderError:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                    raise
                except Exception as fb_err:
                    logger.debug(f"YouTube fallback audio error: {fb_err}")
            elif is_twitter_url(url) or is_instagram_url(url):
                try:
                    vid_res = await asyncio.to_thread(
                        self._download_twitter if is_twitter_url(url) else self._download_instagram,
                        url,
                        temp_dir,
                    )
                    if vid_res and vid_res.get("file_path") and Path(vid_res["file_path"]).suffix.lower() in VIDEO_EXTS:
                        v_path = Path(vid_res["file_path"])
                        out_mp3 = temp_dir / f"extracted_{uuid.uuid4().hex[:8]}.mp3"
                        subprocess.run(
                            [FFMPEG_EXE, "-y", "-i", str(v_path), "-vn", "-acodec", "libmp3lame", "-b:a", "192k", str(out_mp3)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3600,
                        )
                        v_path.unlink(missing_ok=True)
                        if out_mp3.exists() and out_mp3.stat().st_size > 500:
                            dur = vid_res.get("duration") or self._get_file_duration(out_mp3)
                            out_mp3, parts, _, is_split, mb = self._enforce_size_or_split(
                                out_mp3, temp_dir, duration=dur, media_type="audio", platform_label=detect_platform(url)
                            )
                            return {
                                "type": "audio",
                                "file_path": out_mp3,
                                "file_paths": parts,
                                "is_split": is_split,
                                "thumb_file": vid_res.get("thumb_file"),
                                "dir_path": temp_dir,
                                "title": vid_res.get("title") or "Audio",
                                "uploader": vid_res.get("uploader") or detect_platform(url),
                                "duration": dur,
                                "filesize_mb": mb,
                            }
                except Exception as social_aud_err:
                    logger.debug("Social video-to-MP3 fallback error: %s", social_aud_err)

            shutil.rmtree(temp_dir, ignore_errors=True)
            logger.error(f"Audio download failed: {err}")
            err_lower = str(err).lower()
            if is_youtube_url(url) and any(k in err_lower for k in ("sign in", "bot", "confirm you", "po token", "cookies")):
                raise DownloaderError(
                    "YouTube blocked unauthenticated audio extraction from this server IP across all direct and relay engines. "
                    "Upload fresh YouTube cookies via /cookies or set YOUTUBE_PROXY in environment variables."
                )
            raise DownloaderError(f"Audio download failed: {err}")

        mp3_files = list(temp_dir.glob("*.mp3"))
        if not mp3_files:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise DownloaderError("Audio file was not generated.")

        target_file = mp3_files[0]
        duration = (info or {}).get("duration", 0) or self._get_file_duration(target_file)
        target_file, parts, _, is_split, filesize_mb = self._enforce_size_or_split(
            target_file,
            temp_dir,
            duration=duration,
            media_type="audio",
            platform_label=detect_platform(url),
        )

        # Process thumbnail for Telegram audio player cover art
        thumb_file = None
        for img_ext in ("*.jpg", "*.jpeg", "*.webp", "*.png"):
            imgs = list(temp_dir.glob(img_ext))
            if imgs:
                raw_thumb = imgs[0]
                try:
                    with Image.open(raw_thumb) as img:
                        thumb_path = temp_dir / "thumb.jpg"
                        img.convert("RGB").save(thumb_path, "JPEG", quality=90)
                        thumb_file = thumb_path
                except Exception:
                    thumb_file = raw_thumb
                break

        title = (info or {}).get("title", "Audio")
        uploader = (info or {}).get("uploader") or (info or {}).get("channel", "Unknown")
        duration = (info or {}).get("duration", 0)

        return {
            "type": "audio",
            "file_path": target_file,
            "file_paths": parts,
            "is_split": is_split,
            "thumb_file": thumb_file,
            "dir_path": temp_dir,
            "title": title,
            "uploader": uploader,
            "duration": duration,
            "filesize_mb": filesize_mb,
        }

    @staticmethod
    def cleanup(dir_path: Path) -> None:
        """Safely clean up temporary files."""
        try:
            if dir_path and dir_path.exists():
                shutil.rmtree(dir_path, ignore_errors=True)
        except Exception as e:
            logger.warning(f"Error cleaning up temp directory {dir_path}: {e}")

import os
import json
from pathlib import Path
from typing import Dict, Any, Optional
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # Fallback minimal .env loader if python-dotenv is not installed
    _env_path = Path(__file__).resolve().parent / ".env"
    if _env_path.exists():
        try:
            with open(_env_path, "r", encoding="utf-8") as _f:
                for _line in _f:
                    _line = _line.strip()
                    if _line and not _line.startswith("#") and "=" in _line:
                        _k, _v = _line.split("=", 1)
                        os.environ.setdefault(_k.strip(), _v.strip())
        except Exception:
            pass

BASE_DIR = Path(__file__).resolve().parent

# Application Version
BOT_VERSION = "2.10.0"

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_API_ID = os.getenv("TELEGRAM_API_ID", "").strip()
TELEGRAM_API_HASH = os.getenv("TELEGRAM_API_HASH", "").strip()

# Optional DiskWala extraction API key and custom resolver URL
DISKWALA_API_KEY = os.getenv("DISKWALA_API_KEY", "").strip()
DISKWALA_API_URL = os.getenv("DISKWALA_API_URL", "").strip()

# Optional custom Cobalt API instance for YouTube / Instagram fallback
COBALT_API_URL = os.getenv("COBALT_API_URL", "").strip()
COBALT_API_KEY = os.getenv("COBALT_API_KEY", "").strip()

# Optional external proxy & custom federated relay endpoints for YouTube IP bypass
YOUTUBE_PROXY = (os.getenv("YOUTUBE_PROXY", "") or os.getenv("PROXY_URL", "")).strip()
PIPED_API_URL = os.getenv("PIPED_API_URL", "").strip()
INVIDIOUS_API_URL = os.getenv("INVIDIOUS_API_URL", "").strip()

# Admin contact information
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "@RahilAnw4r").strip()
ADMIN_LINK = os.getenv("ADMIN_LINK", f"https://t.me/{ADMIN_USERNAME.lstrip('@')}").strip()
BUYMEACOFFEE_URL = os.getenv("BUYMEACOFFEE_URL", "https://buymeacoffee.com/rahilanwar").strip()
ADMIN_ID = os.getenv("ADMIN_ID", "").strip()
ADMIN_USER_IDS = set()
if ADMIN_ID:
    for _aid in ADMIN_ID.split(","):
        _aid = _aid.strip()
        if _aid.isdigit():
            ADMIN_USER_IDS.add(int(_aid))

# Telegram Bot API Server Configuration
# Leave empty or unset to use official Telegram Cloud API (50 MB upload limit).
# Set to local server URL (e.g. "http://localhost:8081" or "http://127.0.0.1:8081") to unlock up to 2000 MB (2 GB) uploads!
LOCAL_BOT_API_URL = os.getenv("LOCAL_BOT_API_URL", "").strip()
# Set to True if the bot and local Bot API server share filesystem access for zero-copy delivery
LOCAL_BOT_API_LOCAL_MODE = os.getenv("LOCAL_BOT_API_LOCAL_MODE", "true").lower() in ("1", "true", "yes")

# Auto-start local bot API server daemon if installed and credentials are configured
AUTO_START_LOCAL_BOT_API = os.getenv("AUTO_START_LOCAL_BOT_API", "true").lower() in ("1", "true", "yes")

# Maximum upload file size in megabytes (Default: 50 MB on official cloud API; 2000 MB if Local Bot API is set)
_default_max_size = 2000.0 if (LOCAL_BOT_API_URL or (AUTO_START_LOCAL_BOT_API and TELEGRAM_API_ID and TELEGRAM_API_HASH)) else 50.0
try:
    _env_max = float(os.getenv("MAX_FILE_SIZE_MB", str(_default_max_size)))
except ValueError:
    _env_max = _default_max_size

# Safety guard: Telegram official Cloud API strictly caps bot uploads at 50 MB.
# Allow up to 2000 MB if Local Bot API is set or can be auto-started with credentials
if not LOCAL_BOT_API_URL and not (AUTO_START_LOCAL_BOT_API and TELEGRAM_API_ID and TELEGRAM_API_HASH) and _env_max > 50.0:
    MAX_FILE_SIZE_MB = 50.0
else:
    MAX_FILE_SIZE_MB = _env_max


def is_local_api_active() -> bool:
    """Check if Local Telegram Bot API server is configured and actively responding."""
    if not LOCAL_BOT_API_URL:
        return False
    try:
        from urllib.parse import urlparse
        import socket
        parsed = urlparse(LOCAL_BOT_API_URL)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 8081
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except Exception:
        return False


def get_max_upload_mb() -> float:
    """Return the verified maximum upload ceiling in MB supported by the active server."""
    if is_local_api_active() and MAX_FILE_SIZE_MB > 50.0:
        return float(MAX_FILE_SIZE_MB)
    return 50.0

# Automatically split oversized videos into seamless parts
AUTO_SPLIT_OVERSIZED_VIDEOS = os.getenv("AUTO_SPLIT_OVERSIZED_VIDEOS", "true").lower() in ("1", "true", "yes")

# Optional lossy compression (Default: False)
ENABLE_VIDEO_COMPRESSION = os.getenv("ENABLE_VIDEO_COMPRESSION", "false").lower() in ("1", "true", "yes")

# Forced channel membership (set to empty or "none" to disable)
FORCE_SUB_CHANNEL = os.getenv("FORCE_SUB_CHANNEL", "@BootScreenCommunity").strip()
FORCE_SUB_LABEL = os.getenv("FORCE_SUB_LABEL", "Community").strip() or "Community"

def get_force_sub_chat_id() -> str:
    """Return normalized @username or numeric chat ID for Telegram get_chat_member."""
    ch = (FORCE_SUB_CHANNEL or "").strip()
    if not ch or ch.lower() in ("none", "off", "false", "disable", "disabled"):
        return ""
    if "t.me/" in ch:
        ch = ch.split("t.me/", 1)[1].split("?", 1)[0].strip("/")
    if ch.lstrip("-").isdigit():
        return ch
    return "@" + ch.lstrip("@")


def get_force_sub_url() -> str:
    """Return canonical https://t.me/<handle> invite URL for FORCE_SUB_CHANNEL."""
    chat_id = get_force_sub_chat_id()
    if not chat_id or chat_id.lstrip("-").isdigit():
        return ""
    return f"https://t.me/{chat_id.lstrip('@')}"

# Promotional buttons attached to media responses (Mod APKs + 4K Wallpapers)
PROMO_CHANNELS_ENABLED = os.getenv("PROMO_CHANNELS_ENABLED", "true").lower() in ("1", "true", "yes")
MOD_APK_CHANNEL = os.getenv("MOD_APK_CHANNEL", "ModRepository").strip().lstrip("@")
WALLPAPER_CHANNEL = os.getenv("WALLPAPER_CHANNEL", "WallpapersRepository").strip().lstrip("@")
MOD_APK_URL = f"https://t.me/{MOD_APK_CHANNEL}" if MOD_APK_CHANNEL else ""
WALLPAPER_URL = f"https://t.me/{WALLPAPER_CHANNEL}" if WALLPAPER_CHANNEL else ""

# Optional: Restrict bot access to specific Telegram user IDs
_allowed_raw = os.getenv("ALLOWED_TELEGRAM_USER_IDS", "").strip()
ALLOWED_TELEGRAM_USER_IDS = [
    int(uid.strip()) for uid in _allowed_raw.split(",") if uid.strip().isdigit()
]

# Optional: Path to cookies.txt or direct cookies content from environment variable
COOKIES_FILE: Optional[Path] = None


def _clean_cookie_content(raw: str) -> str:
    """
    Normalize raw cookie string into standard Netscape format.
    Supports:
      - Standard Netscape tab-separated lines
      - Base64-encoded cookie text
      - JSON format (EditThisCookie, Cookie-Editor, browser extension exports)
      - Space-separated lines normalized to tabs
      - Raw header format (key=val; key2=val2)
      - Sanitization and removal of invalid/corrupt entries
    """
    import base64

    raw = raw.strip()
    if not raw:
        return ""

    # 1. Check if base64 encoded
    try:
        decoded = base64.b64decode(raw, validate=True).decode("utf-8", errors="ignore")
        if any(k in decoded for k in ("youtube.com", "instagram.com", "terabox", "Netscape", "\t", "name", "value")):
            raw = decoded.strip()
    except Exception:
        pass

    # 2. Check if JSON format (e.g. from EditThisCookie, Cookie-Editor)
    if raw.startswith(("[", "{")):
        try:
            parsed = json.loads(raw)
            cookie_list = parsed if isinstance(parsed, list) else parsed.get("cookies", [])
            if isinstance(cookie_list, list) and cookie_list:
                lines = [
                    "# Netscape HTTP Cookie File",
                    "# http://curl.haxx.se/rfc/cookie_spec.html",
                    "# This file was generated by universal-media-downloader-bot. Do not edit.\n",
                ]
                for c in cookie_list:
                    if not isinstance(c, dict):
                        continue
                    domain = str(c.get("domain", "")).strip()
                    name = str(c.get("name", "")).strip()
                    value = str(c.get("value", "")).strip()
                    if not domain or not name:
                        continue
                    flag = "TRUE" if domain.startswith(".") else "FALSE"
                    path = str(c.get("path", "/") or "/").strip()
                    secure = "TRUE" if c.get("secure") else "FALSE"
                    try:
                        exp_val = c.get("expirationDate") or c.get("expires") or 2147483647
                        expires = str(int(float(exp_val)))
                    except Exception:
                        expires = "2147483647"
                    lines.append(f"{domain}\t{flag}\t{path}\t{secure}\t{expires}\t{name}\t{value}")
                if len(lines) > 3:
                    return "\n".join(lines) + "\n"
        except Exception:
            pass

    # 3. Normalize literal \r\n and \n sequences from single-line environment variables
    if "\\n" in raw:
        raw = raw.replace("\\r\\n", "\n").replace("\\n", "\n")

    # 4. Line by line parsing and validation
    lines = [
        "# Netscape HTTP Cookie File",
        "# http://curl.haxx.se/rfc/cookie_spec.html",
        "# This file was generated by universal-media-downloader-bot. Do not edit.\n",
    ]
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Convert space-separated columns to tabs if applicable
        if "\t" not in line:
            parts = line.split(None, 6)
            if len(parts) == 7 and parts[1].upper() in ("TRUE", "FALSE"):
                line = "\t".join(parts)
        parts = line.split("\t")
        if len(parts) == 7 and parts[0]:
            lines.append(line)

    # 5. Fallback for raw HTTP Cookie header strings: key=val; key2=val2
    if len(lines) <= 3 and "=" in raw and "\t" not in raw:
        pairs = [p.strip() for p in raw.split(";") if "=" in p]
        for p in pairs:
            k, v = p.split("=", 1)
            k, v = k.strip(), v.strip()
            if not k or not v:
                continue
            domain = ".youtube.com"
            if k in ("sessionid", "ds_user_id", "csrftoken", "mid", "ig_did"):
                domain = ".instagram.com"
            elif k in ("ndus",):
                domain = ".terabox.com"
            lines.append(f"{domain}\tTRUE\t/\tTRUE\t2147483647\t{k}\t{v}")

    if len(lines) <= 3:
        return ""
    return "\n".join(lines) + "\n"


def reload_cookies() -> Optional[Path]:
    """Reload and validate cookies file from environment variable or disk."""
    global COOKIES_FILE

    # Attempt to reload .env so edits to .env take effect immediately
    try:
        from dotenv import load_dotenv
        _env = BASE_DIR / ".env"
        if _env.exists():
            load_dotenv(_env, override=True)
    except Exception:
        pass

    cookie_parts = []
    for var in ("COOKIES_CONTENT", "YOUTUBE_COOKIES", "INSTAGRAM_COOKIES"):
        val = os.getenv(var, "").strip()
        if val:
            cookie_parts.append(val)
    ig_sess = os.getenv("INSTAGRAM_SESSION_ID", "").strip()
    if ig_sess:
        cookie_parts.append(f"sessionid={ig_sess}")

    _cookies_content = "\n".join(cookie_parts)
    _cookies_env = os.getenv("COOKIES_FILE", "").strip()

    if _cookies_content:
        c_file = BASE_DIR / "cookies.txt"
        try:
            cleaned = _clean_cookie_content(_cookies_content)
            if cleaned:
                with open(c_file, "w", encoding="utf-8") as f:
                    f.write(cleaned)
                COOKIES_FILE = c_file
                return COOKIES_FILE
        except Exception:
            pass

    if _cookies_env:
        cand = Path(_cookies_env).resolve() if Path(_cookies_env).is_absolute() else (BASE_DIR / _cookies_env).resolve()
        if cand.exists() and cand.stat().st_size > 10:
            COOKIES_FILE = cand
            return COOKIES_FILE

    default_file = BASE_DIR / "cookies.txt"
    if default_file.exists() and default_file.stat().st_size > 10:
        COOKIES_FILE = default_file
        return COOKIES_FILE

    COOKIES_FILE = None
    return None


def save_cookies_file(content: str) -> bool:
    """Save updated cookies content into BASE_DIR / cookies.txt."""
    global COOKIES_FILE
    try:
        cleaned = _clean_cookie_content(content)
        if not cleaned:
            return False
        c_file = BASE_DIR / "cookies.txt"
        with open(c_file, "w", encoding="utf-8") as f:
            f.write(cleaned)
        COOKIES_FILE = c_file
        return True
    except Exception:
        return False


def delete_cookies_file() -> bool:
    """Delete the saved cookies.txt file and reset COOKIES_FILE to None."""
    global COOKIES_FILE
    try:
        c_file = BASE_DIR / "cookies.txt"
        if c_file.exists():
            c_file.unlink()
        COOKIES_FILE = None
        return True
    except Exception:
        return False


def get_cookies_status() -> Dict[str, Any]:
    """Get diagnostic information about currently loaded cookies."""
    reload_cookies()
    has_tb_login = bool(os.getenv("TERABOX_COOKIE") or os.getenv("NDUS"))
    if not COOKIES_FILE or not COOKIES_FILE.exists():
        return {
            "loaded": has_tb_login,
            "message": "TeraBox session active from .env (cookie-less mobile bypass for YouTube)." if has_tb_login else "No cookies file found. Bot is running in cookie-less mobile client bypass mode.",
            "path": None,
            "total_cookies": 1 if has_tb_login else 0,
            "youtube_cookies": 0,
            "instagram_cookies": 0,
            "terabox_cookies": 1 if has_tb_login else 0,
            "has_login": False,
            "has_ig_login": False,
            "has_tb_login": has_tb_login,
        }

    try:
        size = COOKIES_FILE.stat().st_size
        lines = 0
        yt_count = 0
        ig_count = 0
        tb_count = 0
        has_login = False
        has_ig_login = False
        with open(COOKIES_FILE, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if len(line.split("\t")) == 7:
                    lines += 1
                if "youtube.com" in line:
                    yt_count += 1
                    if any(k in line for k in ("LOGIN_INFO", "SID", "SSID", "HSID", "__Secure-3PSID")):
                        has_login = True
                if "instagram.com" in line:
                    ig_count += 1
                    if any(k in line for k in ("sessionid", "ds_user_id")):
                        has_ig_login = True
                if "terabox" in line or "1024tera" in line or "ndus" in line:
                    tb_count += 1
                    if "ndus" in line:
                        has_tb_login = True

        if has_tb_login and tb_count == 0:
            tb_count = 1
            lines += 1

        yt_state = "logged in" if has_login else ("present" if yt_count > 0 else "none")
        ig_state = "logged in" if has_ig_login else ("present" if ig_count > 0 else "none")
        tb_state = "logged in" if has_tb_login else ("present" if tb_count > 0 else "bypass")

        return {
            "loaded": True,
            "path": str(COOKIES_FILE),
            "size_bytes": size,
            "total_cookies": lines,
            "youtube_cookies": yt_count,
            "instagram_cookies": ig_count,
            "terabox_cookies": tb_count,
            "has_login": has_login,
            "has_ig_login": has_ig_login,
            "has_tb_login": has_tb_login,
            "message": f"Active ({yt_count} YouTube [{yt_state}], {ig_count} Instagram [{ig_state}], {tb_count} TeraBox [{tb_state}]).",
        }
    except Exception as e:
        return {
            "loaded": False,
            "message": f"Error reading cookies file: {e}",
            "path": str(COOKIES_FILE),
            "total_cookies": 0,
            "youtube_cookies": 0,
            "instagram_cookies": 0,
            "terabox_cookies": 0,
            "has_login": False,
            "has_ig_login": False,
            "has_tb_login": False,
        }


def get_api_server_info() -> Dict[str, Any]:
    """Get diagnostic information about the Telegram Bot API server and file limits."""
    is_local = is_local_api_active()
    return {
        "version": BOT_VERSION,
        "is_local": is_local,
        "base_url": LOCAL_BOT_API_URL if is_local else "https://api.telegram.org",
        "local_mode": LOCAL_BOT_API_LOCAL_MODE if is_local else False,
        "max_filesize_mb": get_max_upload_mb(),
        "auto_split": AUTO_SPLIT_OVERSIZED_VIDEOS,
        "compression_enabled": ENABLE_VIDEO_COMPRESSION,
    }


# Initialize cookies on module load
reload_cookies()


def is_user_allowed(user_id: int) -> bool:
    """Check if the user is authorized to use the bot."""
    if not ALLOWED_TELEGRAM_USER_IDS:
        return True  # Allow all users if whitelist is not set
    return user_id in ALLOWED_TELEGRAM_USER_IDS


def is_admin(user) -> bool:
    """Check if a Telegram user has admin privileges."""
    if not user:
        return False
    # Check developer username
    if getattr(user, "username", None) and user.username.lower().replace("@", "") == "rahilanw4r":
        return True
    # Check admin ID from env
    if getattr(user, "id", None) and (user.id in ADMIN_USER_IDS or (ADMIN_ID and str(user.id) == ADMIN_ID)):
        return True
    return False


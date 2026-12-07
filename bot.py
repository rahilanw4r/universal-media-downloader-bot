import os
import sys
import html
import json
import time
import uuid
import atexit
import socket
import asyncio
import logging
import threading
from urllib.parse import urlparse
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple
from telegram import (
    Update,
    InputMediaPhoto,
    InputMediaVideo,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    BotCommand,
    BotCommandScopeChat,
)
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# Ensure UTF-8 output on Windows consoles
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config
import analytics
from downloader import (
    MediaDownloader,
    find_urls,
    detect_platform,
    detect_link_type,
    parse_profile_input,
    is_profile_url,
    render_progress_bar,
    DownloaderError,
    VIDEO_EXTS,
)

# Configure logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# Initialize Downloader
downloader = MediaDownloader()

# Concurrency limiter to protect host from CPU/memory exhaustion
MAX_CONCURRENT_DOWNLOADS = max(1, int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "5")))
download_semaphore: Optional[asyncio.Semaphore] = None
_active_downloads_count = 0


def get_download_semaphore() -> asyncio.Semaphore:
    """Lazy initialize download semaphore on active event loop."""
    global download_semaphore
    if download_semaphore is None:
        download_semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
    return download_semaphore


def get_active_downloads_count() -> int:
    """Return number of currently running download tasks."""
    return max(0, _active_downloads_count)

# Active URL sessions for quick actions
url_sessions: Dict[str, Dict[str, Any]] = {}


def cleanup_expired_sessions() -> None:
    """Purge sessions older than 1 hour to prevent memory buildup."""
    now = time.time()
    expired = [sid for sid, data in url_sessions.items() if now - data.get("time", 0) > 3600]
    for sid in expired:
        url_sessions.pop(sid, None)


# Active background download tasks per user / chat ID
user_active_tasks: Dict[int, List[asyncio.Task]] = {}


def register_user_task(user_id: int, task: asyncio.Task) -> None:
    """Register an active async task for a user so /stop can cancel it."""
    if user_id not in user_active_tasks:
        user_active_tasks[user_id] = []
    user_active_tasks[user_id].append(task)

    def _cleanup(_):
        tasks = user_active_tasks.get(user_id, [])
        if task in tasks:
            tasks.remove(task)
        if not tasks:
            user_active_tasks.pop(user_id, None)

    task.add_done_callback(_cleanup)


def cancel_user_tasks(user_id: int) -> int:
    """Cancel all active tasks for a user, returning count of tasks cancelled."""
    tasks = user_active_tasks.pop(user_id, [])
    cancelled = 0
    for task in tasks:
        if not task.done():
            task.cancel()
            cancelled += 1
    return cancelled


def _stop_button_markup() -> InlineKeyboardMarkup:
    """Inline single-tap stop button attached to active download status messages."""
    return InlineKeyboardMarkup([[InlineKeyboardButton("🛑 Stop Download", callback_data="stop_active")]])


class ProgressTracker:
    """Handles rate-limited message editing for live download progress."""

    def __init__(self, message, loop: asyncio.AbstractEventLoop, platform: str):
        self.message = message
        self.loop = loop
        self.platform = platform
        self.last_update_time = 0.0
        self.last_percent = -1.0

    def on_progress(self, data: Dict[str, Any]):
        now = time.time()
        percent = data.get("percent", 0) or 0

        # Update at most once every 1.6s to avoid Telegram rate limits
        if now - self.last_update_time < 1.6:
            return
        if abs(percent - self.last_percent) < 3.0 and percent < 98.0:
            return

        self.last_update_time = now
        self.last_percent = percent

        bar = render_progress_bar(percent, width=10)
        speed = data.get("speed", 0) or 0
        speed_mb = speed / (1024 * 1024)
        dl_mb = (data.get("downloaded", 0) or 0) / (1024 * 1024)
        total_mb = (data.get("total", 0) or 0) / (1024 * 1024)
        eta = data.get("eta", 0) or 0

        size_str = f"{dl_mb:.1f} MB / {total_mb:.1f} MB" if total_mb > 0 else f"{dl_mb:.1f} MB"
        lines = [
            f"⏳ <b>Downloading from {html.escape(self.platform)}...</b>\n",
            f"<code>{html.escape(bar)}</code>",
            f"⚡ <b>Speed:</b> {speed_mb:.1f} MB/s" if speed > 0 else "⚡ <b>Status:</b> Streaming...",
            f"📦 <b>Size:</b> {size_str}",
        ]
        if eta > 0:
            eta_str = format_duration(eta) or f"{int(eta)}s"
            lines.append(f"⏱️ <b>ETA:</b> {eta_str}")

        text = "\n".join(lines)
        markup = _stop_button_markup()

        async def _edit():
            try:
                await self.message.edit_text(text, reply_markup=markup, parse_mode=ParseMode.HTML)
            except Exception:
                pass

        asyncio.run_coroutine_threadsafe(_edit(), self.loop)


async def require_channel_membership(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Require users to join the public updates channel before using bot features."""
    user = update.effective_user
    if not user:
        return False

    # Admins always bypass channel requirement
    if config.is_admin(user):
        return True

    # Group and supergroup chats bypass channel requirement so group downloads work smoothly
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        return True

    channel = config.FORCE_SUB_CHANNEL
    if not channel or channel.lower() in ("none", "off", "false", "disable", "disabled"):
        return True

    clean_channel = channel.lstrip("@")
    channel_url = f"https://t.me/{clean_channel}"

    try:
        member = await context.bot.get_chat_member(chat_id=channel, user_id=user.id)
        if member.status in ("member", "administrator", "creator"):
            return True
    except Exception as e:
        # If bot is not in the channel or lacks permissions, fail open gracefully
        logger.warning(f"Could not verify membership in {channel}: {e}. Failing open.")
        return True

    message = (
        f"🔒 <b>Join our updates channel to use this bot!</b>\n\n"
        f"1. Tap <b>Join Channel</b> below to join {html.escape(channel)}.\n"
        f"2. Return here and tap <b>I've Joined</b> to continue."
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 Join Channel", url=channel_url)],
        [InlineKeyboardButton("✅ I've Joined", callback_data="check_membership")],
    ])
    if update.message:
        await update.message.reply_text(message, reply_markup=keyboard, parse_mode=ParseMode.HTML)
    elif update.callback_query and update.callback_query.message:
        await update.callback_query.message.reply_text(message, reply_markup=keyboard, parse_mode=ParseMode.HTML)
    return False


async def check_user_auth(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Authorize user, verify channel membership, and record user activity immediately."""
    user = update.effective_user
    if not user:
        return False

    # 1. Permanently track user in database immediately (every interaction is recorded forever)
    analytics.track_user(user.id, user.username, user.first_name)

    if not config.is_user_allowed(user.id):
        if update.effective_message:
            await update.effective_message.reply_text(
                f"⛔ <b>Access Denied</b>: You are not authorized to use this bot.\n"
                f"Your User ID is: <code>{user.id}</code>\n"
                f"Contact Admin: <a href=\"{config.ADMIN_LINK}\">{html.escape(config.ADMIN_USERNAME)}</a>",
                parse_mode=ParseMode.HTML,
            )
        return False

    return await require_channel_membership(update, context)


def _build_start_view(user, bot_username: str = "") -> Tuple[str, InlineKeyboardMarkup]:
    """Build rich /start greeting card and interactive navigation buttons."""
    add_group_url = f"https://t.me/{bot_username}?startgroup=true" if bot_username else None
    active_max = config.get_max_upload_mb()
    mode_tag = "🚀 2,000 MB Local Bot API" if active_max >= 1000 else "☁️ Cloud API (Auto-Split Active)"
    first_name = html.escape(getattr(user, "first_name", None) or "there")

    welcome_text = (
        f"👋 <b>Hello, {first_name}!</b>\n\n"
        f"Welcome to <b>Universal Media Downloader</b> <code>v{config.BOT_VERSION}</code> ⚡\n"
        "Download videos, audio, 50-item carousels, documents, and HD avatars in <b>100% original quality</b> from "
        "<b>YouTube, Instagram, TikTok, X (Twitter), Reddit, Threads, TeraBox, DiskWala, Pinterest, GitHub</b> & 1,000+ sites.\n\n"
        f"⚙️ <b>Engine Mode:</b> <code>{mode_tag}</code>\n"
        "👥 <b>Group Ready:</b> Add me to any group chat or reply with <code>/dl</code>, <code>/mp3</code>, or <code>/pfp</code>!\n\n"
        "📌 <b>Quick Commands:</b>\n"
        "• <b>Send any link(s)</b> — Instant original-quality download (up to 3 links/msg)\n"
        "• <code>/dl [720|1080] &lt;link&gt;</code> — Download via command or specific resolution\n"
        "• <code>/mp3 &lt;link&gt;</code> — Extract 192 kbps MP3 with album artwork\n"
        "• <code>/pfp &lt;user or link&gt;</code> — Full-resolution profile avatar across 8+ platforms\n"
        "• <code>/stop</code> — Cancel active downloads & clear sessions\n"
        "• <code>/channels</code> — Mod APKs, 4K Wallpapers & Community channels\n"
        "• <code>/server</code> • <code>/stats</code> • <code>/ping</code> • <code>/help</code>\n\n"
        f"💬 <b>Community:</b> <a href=\"https://t.me/BootScreenCommunity\">@BootScreenCommunity</a> • "
        f"👑 <b>Dev:</b> <a href=\"{config.ADMIN_LINK}\">{config.ADMIN_USERNAME}</a>"
    )

    keyboard = []
    if add_group_url:
        keyboard.append([InlineKeyboardButton("➕ Add Me to Your Group", url=add_group_url)])
    keyboard.append([
        InlineKeyboardButton("📖 User Guide", callback_data="open_help"),
        InlineKeyboardButton("🚀 Server & Limits", callback_data="open_server"),
    ])
    promo_row = get_promo_buttons_row()
    if promo_row:
        keyboard.append(promo_row)
    keyboard.append([
        InlineKeyboardButton("🌟 All Channels", callback_data="open_channels"),
        InlineKeyboardButton("📊 Stats", callback_data="refresh_stats"),
        InlineKeyboardButton("💬 Admin", callback_data="open_admin"),
    ])
    return welcome_text, InlineKeyboardMarkup(keyboard)


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command with rich greeting, command directory, and quick buttons."""
    if not await check_user_auth(update, context):
        return

    bot_username = context.bot.username if (context.bot and context.bot.username) else ""
    welcome_text, reply_markup = _build_start_view(update.effective_user, bot_username)

    await update.effective_message.reply_text(
        welcome_text,
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


def _build_help_view(user) -> Tuple[str, InlineKeyboardMarkup]:
    """Build full User Manual card and inline navigation keyboard."""
    is_adm = config.is_admin(user)
    admin_section = ""
    if is_adm:
        admin_section = (
            "\n👑 <b>Admin Commands:</b>\n"
            "• <code>/changelog</code> — Latest release notes & broadcast draft\n"
            "• <code>/cookies</code> — Cookie diagnostics, paste upload, or <code>clear</code>\n"
            "• <code>/clean</code> — Purge leftover temp folders in <code>downloads/</code>\n"
            "• <code>/broadcast &lt;msg&gt;</code> — Send announcement to all bot users\n"
            "• <i>Send cookies.txt / cookies.json directly in chat to update</i>\n"
        )

    help_text = (
        "📖 <b>Universal Downloader — User Manual</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "📥 <b>Instant Downloading:</b>\n"
        "• Paste up to <b>3 public links</b> per message (or forward media with a link in its caption).\n"
        "• Use <code>/dl [360|480|720|1080] &lt;link&gt;</code> to pick a target resolution or invoke in privacy-mode groups.\n"
        "• <i>Pro Tip: Reply to any shared link message with <code>/dl</code>, <code>/mp3</code>, or <code>/pfp</code>!</i>\n\n"
        "✂️ <b>Zero Size Ceilings:</b>\n"
        "• Oversized videos, MP3s, archives/ZIPs, and up to <b>50-item carousels</b> are automatically split or batched instead of failing.\n\n"
        "📌 <b>All Commands:</b>\n"
        "• <code>/start</code> — Welcome hub & quick menu\n"
        "• <code>/dl [res] &lt;url&gt;</code> — Download link (supports groups & resolution cap)\n"
        "• <code>/mp3 &lt;url&gt;</code> — Extract 192k MP3 audio + cover art\n"
        "• <code>/pfp &lt;user|url&gt;</code> — Download HD profile picture / avatar\n"
        "• <code>/stop</code> — Cancel active downloads & clear sessions\n"
        "• <code>/ping</code> — Check latency, uptime & concurrency slots\n"
        "• <code>/server</code> — Inspect 2 GB Local Bot API / Cloud API mode\n"
        "• <code>/channels</code> — Explore official Mod APK & 4K Wallpaper channels\n"
        "• <code>/stats</code> — View download analytics\n"
        "• <code>/about</code> — Architecture & version info\n"
        "• <code>/admin</code> — Developer contact & support\n"
        f"{admin_section}\n"
        f"💬 <b>Community:</b> <a href=\"https://t.me/BootScreenCommunity\">@BootScreenCommunity</a> • "
        f"👑 <b>Dev:</b> <a href=\"{config.ADMIN_LINK}\">{config.ADMIN_USERNAME}</a>"
    )

    rows = [
        [
            InlineKeyboardButton("🏠 Main Menu", callback_data="open_start"),
            InlineKeyboardButton("🚀 Server Status", callback_data="open_server"),
        ]
    ]
    promo_row = get_promo_buttons_row()
    if promo_row:
        rows.append(promo_row)
    rows.append([
        InlineKeyboardButton("🌟 Channel Network", callback_data="open_channels"),
        InlineKeyboardButton("💬 Chat with Admin", url=config.ADMIN_LINK),
    ])
    keyboard = InlineKeyboardMarkup(rows)
    return help_text, keyboard


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /help command."""
    if not await check_user_auth(update, context):
        return

    help_text, reply_markup = _build_help_view(update.effective_user)
    await update.effective_message.reply_text(
        help_text,
        reply_markup=reply_markup,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


def _build_channels_view() -> Tuple[str, InlineKeyboardMarkup]:
    """Build curated channel promotion showcase with Mod APKs, 4K Wallpapers, Updates & Community."""
    mod_handle = getattr(config, "MOD_APK_CHANNEL", "").strip()
    wall_handle = getattr(config, "WALLPAPER_CHANNEL", "").strip()
    comm_handle = getattr(config, "COMMUNITY_CHANNEL", "").strip()
    upd_handle = getattr(config, "UPDATES_CHANNEL", "").strip()

    lines = [
        "🌟 <b>Official Channel Network</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n",
        "Unlock our curated Telegram ecosystem for daily apps, setups, and bot updates:\n",
    ]
    if mod_handle:
        lines.append(f"📱 <b>Mod APKs & Unlocked Apps:</b> @{html.escape(mod_handle)}\n  <i>Verified ad-free, patched & premium Android builds</i>")
    if wall_handle:
        lines.append(f"🖼️ <b>4K & AMOLED Wallpapers:</b> @{html.escape(wall_handle)}\n  <i>Hand-picked ultra-HD mobile & desktop artwork</i>")
    if upd_handle and upd_handle.lower() not in ("none", "off", "false", "disable", "disabled"):
        lines.append(f"📢 <b>Official Updates Channel:</b> @{html.escape(upd_handle)}\n  <i>Feature releases, announcements & changelogs</i>")
    if comm_handle:
        lines.append(f"💬 <b>Community Discussion:</b> @{html.escape(comm_handle)}\n  <i>Support, link requests & user feedback</i>")
    lines.append("\n👇 <i>Tap any button below to join!</i>")

    rows = []
    promo_row = get_promo_buttons_row()
    if promo_row:
        rows.append(promo_row)
    network_row = []
    if getattr(config, "UPDATES_CHANNEL_URL", ""):
        network_row.append(InlineKeyboardButton("📢 Updates Channel", url=config.UPDATES_CHANNEL_URL))
    if getattr(config, "COMMUNITY_CHANNEL_URL", ""):
        network_row.append(InlineKeyboardButton("💬 Community Chat", url=config.COMMUNITY_CHANNEL_URL))
    if network_row:
        rows.append(network_row)
    rows.append([
        InlineKeyboardButton("🏠 Main Menu", callback_data="open_start"),
        InlineKeyboardButton("💬 Contact Developer", url=config.ADMIN_LINK),
    ])
    return "\n".join(lines), InlineKeyboardMarkup(rows)


async def channels_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /channels and /explore commands to showcase Mod APK, Wallpaper & Community channels."""
    if not await check_user_auth(update, context):
        return

    text, keyboard = _build_channels_view()
    await update.effective_message.reply_text(
        text,
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


def _build_admin_support_view() -> tuple[str, InlineKeyboardMarkup]:
    """Build shared Admin & Developer Support text and inline keyboard."""
    admin_text = (
        "👑 <b>Admin & Developer Support</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "• <b>Developer:</b> Rahil Anwar\n"
        f"• <b>Telegram:</b> <a href=\"{config.ADMIN_LINK}\">{config.ADMIN_USERNAME}</a>\n"
        "• <b>GitHub:</b> <a href=\"https://github.com/rahilanw4r/universal-media-downloader-bot\">universal-media-downloader-bot</a>\n\n"
        "💬 <i>Found an unsupported link or issue? Send a message directly below!</i>"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💬 Send Message to @RahilAnw4r", url=config.ADMIN_LINK)],
        [InlineKeyboardButton("🏠 Back to Start", callback_data="open_start")],
    ])
    return admin_text, keyboard


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /admin and /contact commands."""
    if not await check_user_auth(update, context):
        return

    admin_text, keyboard = _build_admin_support_view()
    await update.effective_message.reply_text(
        admin_text,
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /about command."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    active_max = config.get_max_upload_mb()
    about_text = (
        "🤖 <b>Universal Media Downloader</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"• <b>Version:</b> <code>v{config.BOT_VERSION}</code>\n"
        "• <b>Engines:</b> <code>yt-dlp • BotGuard POT • pytubefix • Cobalt • Piped • Invidious • FFmpeg</code>\n"
        f"• <b>Upload Limit:</b> <code>{active_max:.0f} MB</code> (Auto-Split enabled for unlimited size)\n"
        f"• <b>Concurrency:</b> <code>{get_active_downloads_count()} / {MAX_CONCURRENT_DOWNLOADS} active</code>\n"
        f"• <b>Uptime:</b> <code>{analytics.format_uptime()}</code>\n"
        f"• <b>Developer:</b> <a href=\"{config.ADMIN_LINK}\">{config.ADMIN_USERNAME}</a>\n\n"
        "High-craft multi-engine media extractor built for resilience and zero quality loss."
    )

    row = []
    if config.is_admin(user):
        row.append(InlineKeyboardButton("📜 Changelog", callback_data="show_changelog"))
    row.append(InlineKeyboardButton("🚀 Server", callback_data="open_server"))
    row.append(InlineKeyboardButton("💬 Admin", url=config.ADMIN_LINK))
    rows = [row]
    promo_row = get_promo_buttons_row()
    if promo_row:
        rows.append(promo_row)

    await update.effective_message.reply_text(
        about_text,
        reply_markup=InlineKeyboardMarkup(rows),
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


def get_changelog_text() -> str:
    """Generate the latest release announcement text formatted for admin review and group broadcast."""
    return (
        f"📢 <b>Universal Media Downloader v{config.BOT_VERSION} Release Notes</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🚀 <b>v{config.BOT_VERSION} (Latest Release):</b>\n\n"
        "• 🛡️ <b>5-Engine Cookie-Less YouTube IP Bypass:</b>\n"
        "  In-process <code>EmbeddedBotGuardPTP</code> + Deno/Node EJS inside <code>yt-dlp</code>, silent BotGuard <code>pytubefix</code>, Cobalt relay pool, and federated <b>Piped</b> + <b>Invidious</b> proxies.\n\n"
        "• ♾️ <b>Universal Zero-Limit Delivery:</b>\n"
        "  Lossless FFmpeg splitting for videos and MP3 audio, <code>.part001+</code> archive chunking, 50-item carousel batching, and auto document fallback.\n\n"
        "• ⚡ <b>Smarter Bot Controls & Concurrent Tasks:</b>\n"
        "  Added <code>/dl [resolution] &lt;url&gt;</code>, reply-to-message commands (<code>/dl</code>, <code>/mp3</code>, <code>/pfp</code>), caption URL parsing, multi-link detection, and single-tap inline <b>Stop</b> buttons.\n\n"
        "• 📸 <b>Upgraded X (Twitter), Instagram, Reddit & Threads:</b>\n"
        "  SaveInsta JWT + Cobalt Instagram extraction, X Syndication API + video-to-MP3 fallback, full Threads support, and fixed Full HD File re-downloads.\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "💡 <i>Tip: Forward this announcement to your group or use <code>/broadcast</code>!</i>"
    )


async def changelog_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /changelog command - Displays latest release announcement (Admin only)."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if not config.is_admin(user):
        await update.effective_message.reply_text(
            "⛔ <b>Access Denied:</b> This command is restricted to the bot administrator.",
            parse_mode=ParseMode.HTML,
        )
        return

    await update.effective_message.reply_text(get_changelog_text(), parse_mode=ParseMode.HTML)


def _build_stats_view(user) -> tuple[str, InlineKeyboardMarkup]:
    """Build shared analytics dashboard text and keyboard for admin/public views."""
    if config.is_admin(user):
        text = analytics.format_admin_dashboard()
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Refresh Stats", callback_data="refresh_stats")]
        ])
    else:
        text = analytics.format_public_dashboard()
        rows = []
        promo_row = get_promo_buttons_row()
        if promo_row:
            rows.append(promo_row)
        rows.append([
            InlineKeyboardButton("🌟 All Channels", callback_data="open_channels"),
            InlineKeyboardButton("💬 Contact Admin", url=config.ADMIN_LINK),
        ])
        keyboard = InlineKeyboardMarkup(rows)
    return text, keyboard


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /stats and /analytics commands."""
    if not await check_user_auth(update, context):
        return

    text, keyboard = _build_stats_view(update.effective_user)
    await update.message.reply_text(
        text,
        reply_markup=keyboard,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /broadcast <message> - Admin only announcement to all bot users."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if not config.is_admin(user):
        await update.message.reply_text(
            "⛔ <b>Access Denied:</b> This command is restricted to the bot admin.",
            parse_mode=ParseMode.HTML,
        )
        return

    if not context.args:
        await update.message.reply_text(
            "📢 <b>Broadcast Command Usage:</b>\n\n"
            "Send <code>/broadcast &lt;your message&gt;</code> to send an announcement to all registered users.",
            parse_mode=ParseMode.HTML,
        )
        return

    broadcast_text = " ".join(context.args)
    user_ids = analytics.get_all_user_ids(include_blocked=False)

    if not user_ids:
        await update.message.reply_text("⚠️ <i>No registered users found to broadcast to.</i>", parse_mode=ParseMode.HTML)
        return

    status_msg = await update.message.reply_text(
        f"⏳ <b>Broadcasting to {len(user_ids)} users...</b>",
        parse_mode=ParseMode.HTML,
    )

    sent = 0
    blocked = 0
    failed = 0
    formatted_msg = (
        f"📢 <b>Announcement from Admin</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"{html.escape(broadcast_text)}\n\n"
        f"💬 <i>Universal Media Downloader Updates</i>"
    )

    for idx, uid in enumerate(user_ids, 1):
        try:
            await context.bot.send_message(
                chat_id=uid,
                text=formatted_msg,
                parse_mode=ParseMode.HTML,
            )
            sent += 1
            await asyncio.sleep(0.04)  # ~25 msgs/sec safely under Telegram limit
        except Exception as e:
            err_str = str(e).lower()
            if "retry after" in err_str or "flood" in err_str:
                wait_sec = getattr(e, "retry_after", 5) or 5
                await asyncio.sleep(float(wait_sec) + 0.5)
                try:
                    await context.bot.send_message(
                        chat_id=uid,
                        text=formatted_msg,
                        parse_mode=ParseMode.HTML,
                    )
                    sent += 1
                except Exception:
                    failed += 1
            elif "blocked" in err_str or "forbidden" in err_str or "deactivated" in err_str:
                blocked += 1
                analytics.mark_user_blocked(uid)
            else:
                failed += 1

        # Periodic status update every 25 targets
        if idx % 25 == 0 or idx == len(user_ids):
            try:
                await status_msg.edit_text(
                    f"⏳ <b>Broadcasting in progress...</b>\n\n"
                    f"• Progress: {idx}/{len(user_ids)}\n"
                    f"• Delivered: {sent}\n"
                    f"• Blocked / Inactive: {blocked}\n"
                    f"• Errors: {failed}",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass

    await status_msg.edit_text(
        f"✅ <b>Broadcast Completed!</b>\n\n"
        f"• 👥 <b>Total Targets:</b> {len(user_ids)}\n"
        f"• 📬 <b>Delivered:</b> {sent}\n"
        f"• 🚫 <b>Blocked / Inactive:</b> {blocked}\n"
        f"• ⚠️ <b>Errors / Failed:</b> {failed}",
        parse_mode=ParseMode.HTML,
    )


def format_duration(seconds: float) -> str:
    """Format duration in seconds into a friendly human-readable time string (e.g. 03:45 or 1h 12m)."""
    if not seconds or seconds <= 0:
        return ""
    total_sec = int(round(seconds))
    hrs = total_sec // 3600
    mins = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def get_promo_buttons_row() -> List[InlineKeyboardButton]:
    """Build promotional channel buttons row (Mod APKs + 4K Wallpapers) when enabled."""
    if not getattr(config, "PROMO_CHANNELS_ENABLED", False):
        return []
    row: List[InlineKeyboardButton] = []
    if getattr(config, "MOD_APK_URL", ""):
        row.append(InlineKeyboardButton("📱 Mod APKs", url=config.MOD_APK_URL))
    if getattr(config, "WALLPAPER_URL", ""):
        row.append(InlineKeyboardButton("🖼️ 4K Wallpapers", url=config.WALLPAPER_URL))
    return row


def get_promo_caption_footer() -> str:
    """Build tasteful promotional footer for delivered media captions when enabled."""
    if not getattr(config, "PROMO_CHANNELS_ENABLED", False):
        return ""
    links: List[str] = []
    if getattr(config, "MOD_APK_URL", "") and getattr(config, "MOD_APK_CHANNEL", ""):
        links.append(f"📱 <a href=\"{config.MOD_APK_URL}\">Mod APKs</a>")
    if getattr(config, "WALLPAPER_URL", "") and getattr(config, "WALLPAPER_CHANNEL", ""):
        links.append(f"🖼️ <a href=\"{config.WALLPAPER_URL}\">4K Wallpapers</a>")
    if not links:
        return ""
    joined = " • ".join(links)
    return f"\n\n✨ <b>Explore More:</b> {joined}"


def get_media_post_keyboard(
    vid_session_id: Optional[str] = None,
    doc_session_id: Optional[str] = None,
) -> Optional[InlineKeyboardMarkup]:
    """Build action + channel promotion keyboard attached to media outputs."""
    rows = []
    action_row = []
    if vid_session_id:
        action_row.append(
            InlineKeyboardButton("🎵 Extract MP3 Audio", callback_data=f"dl:aud:{vid_session_id}")
        )
    if doc_session_id:
        action_row.append(
            InlineKeyboardButton("📁 Full HD File", callback_data=f"dl:doc:{doc_session_id}")
        )
    if action_row:
        rows.append(action_row)
    promo_row = get_promo_buttons_row()
    if promo_row:
        rows.append(promo_row)
    return InlineKeyboardMarkup(rows) if rows else None


async def _send_or_edit_error(
    status_msg,
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    error_text: str,
) -> None:
    """Edit status_msg with error_text, or delete and send a fresh error message if editing fails."""
    try:
        await status_msg.edit_text(
            text=error_text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception:
        try:
            await status_msg.delete()
        except Exception:
            pass
        await context.bot.send_message(
            chat_id=chat_id,
            text=error_text,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )


async def execute_download(
    chat_id: int,
    status_msg,
    target_url: str,
    platform: str,
    action: str,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: Optional[int] = None,
    force_document: bool = False,
    resolution: Optional[int] = None,
) -> None:
    """Perform download with live progress bar and deliver media to Telegram with concurrency protection."""
    global _active_downloads_count
    cur_task = asyncio.current_task()
    if cur_task:
        register_user_task(user_id or chat_id, cur_task)

    sem = get_download_semaphore()
    if sem.locked():
        try:
            await status_msg.edit_text(
                "⏳ <b>Queued...</b> Server is busy with another download. Your task will start automatically!",
                reply_markup=_stop_button_markup(),
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass

    async with sem:
        _active_downloads_count += 1
        try:
            loop = asyncio.get_running_loop()
            tracker = ProgressTracker(status_msg, loop, platform)
            await _run_execute_download(
                chat_id=chat_id,
                status_msg=status_msg,
                target_url=target_url,
                platform=platform,
                action=action,
                context=context,
                tracker=tracker,
                user_id=user_id or chat_id,
                force_document=force_document,
                resolution=resolution,
            )
        finally:
            _active_downloads_count = max(0, _active_downloads_count - 1)


async def _run_execute_download(
    chat_id: int,
    status_msg,
    target_url: str,
    platform: str,
    action: str,
    context: ContextTypes.DEFAULT_TYPE,
    tracker: ProgressTracker,
    user_id: int,
    force_document: bool = False,
    resolution: Optional[int] = None,
) -> None:
    """Core download and Telegram delivery routine executed under semaphore."""
    if action == "media":
            link_type = detect_link_type(target_url)
            clean_url_lower = target_url.lower()
            is_profile_link = (link_type == "profile" or is_profile_url(target_url))
            is_video_link = (
                not is_profile_link and (
                    link_type == "video"
                    or any(v_kw in clean_url_lower for v_kw in ("/reel/", "/reels/", "/tv/", "/video/", "/watch", "v.redd.it", "tiktok.com", "youtu", "/shorts/"))
                )
            )
            if is_video_link:
                init_action = ChatAction.UPLOAD_VIDEO
            elif link_type in ("image", "profile") or is_profile_link:
                init_action = ChatAction.UPLOAD_PHOTO
            elif link_type == "document":
                init_action = ChatAction.UPLOAD_DOCUMENT
            elif link_type == "audio":
                init_action = ChatAction.UPLOAD_VOICE
            else:
                init_action = ChatAction.TYPING
            try:
                await context.bot.send_chat_action(chat_id=chat_id, action=init_action)
            except Exception:
                pass

            try:
                result = await downloader.download_media(
                    url=target_url,
                    resolution=resolution,
                    progress_callback=tracker.on_progress,
                )
                media_type = result.get("type", "video")
                dir_path = result.get("dir_path")
                title = result.get("title", "Media")
                duration = result.get("duration", 0)
                filesize_mb = result.get("filesize_mb", 0)

                # Save session for quick post-download action buttons
                vid_session_id = uuid.uuid4().hex[:8]
                url_sessions[vid_session_id] = {
                    "url": target_url,
                    "platform": platform,
                    "resolution": resolution,
                    "time": time.time(),
                    "user_id": user_id,
                    "chat_id": chat_id,
                    "file_path": str(result.get("file_path", "")),
                }
                cleanup_expired_sessions()

                # 0. Profile Picture / Avatar delivery
                if result.get("is_profile"):
                    await context.bot.send_chat_action(
                        chat_id=chat_id,
                        action=ChatAction.UPLOAD_DOCUMENT if force_document else ChatAction.UPLOAD_PHOTO,
                    )
                    file_path = result["file_path"]
                    name = result.get("name") or title
                    username = result.get("username", "")
                    bio = result.get("bio", "").strip()
                    profile_url = result.get("profile_url", "")

                    clean_name = name.lstrip("@").strip()
                    clean_username = username.lstrip("@").strip()
                    if not clean_name or clean_name.lower() == clean_username.lower():
                        caption = f"👤 <b>@{html.escape(clean_username)}</b>"
                    else:
                        caption = f"👤 <b>{html.escape(clean_name)}</b> (<code>@{html.escape(clean_username)}</code>)"
                    caption += f"\n\n▫️ <b>Platform:</b> {html.escape(platform)}"
                    if bio:
                        clean_bio = " ".join(bio.split())[:200] + ("..." if len(bio) > 200 else "")
                        caption += f"\n▫️ <b>Bio:</b> <i>{html.escape(clean_bio)}</i>"
                    caption += f"\n▫️ <b>Size:</b> {filesize_mb:.2f} MB{get_promo_caption_footer()}"

                    pfp_buttons = []
                    action_row = []
                    if profile_url and profile_url.startswith("http"):
                        action_row.append(InlineKeyboardButton("🔗 Open Profile", url=profile_url))
                    if not force_document:
                        action_row.append(InlineKeyboardButton("📁 Full HD File", callback_data=f"dl:doc:{vid_session_id}"))
                    if action_row:
                        pfp_buttons.append(action_row)
                    promo_row = get_promo_buttons_row()
                    if promo_row:
                        pfp_buttons.append(promo_row)
                    pfp_keyboard = InlineKeyboardMarkup(pfp_buttons) if pfp_buttons else None

                    with open(file_path, "rb") as f:
                        try:
                            if force_document:
                                await context.bot.send_document(
                                    chat_id=chat_id,
                                    document=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=pfp_keyboard,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                            else:
                                await context.bot.send_photo(
                                    chat_id=chat_id,
                                    photo=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=pfp_keyboard,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                        except Exception as e:
                            err_str = str(e).lower()
                            if "parse entities" in err_str:
                                f.seek(0)
                                plain_caption = f"👤 {name} (@{username})\n\n▫️ Platform: {platform}\n▫️ Size: {filesize_mb:.2f} MB"
                                if force_document:
                                    await context.bot.send_document(
                                        chat_id=chat_id,
                                        document=f,
                                        caption=plain_caption,
                                        reply_markup=pfp_keyboard,
                                        read_timeout=300,
                                        write_timeout=300,
                                    )
                                else:
                                    await context.bot.send_photo(
                                        chat_id=chat_id,
                                        photo=f,
                                        caption=plain_caption,
                                        reply_markup=pfp_keyboard,
                                        read_timeout=300,
                                        write_timeout=300,
                                    )
                            elif "image_process_failed" in err_str:
                                f.seek(0)
                                await context.bot.send_document(
                                    chat_id=chat_id,
                                    document=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=pfp_keyboard,
                                )
                            else:
                                raise
                    analytics.track_download(chat_id, platform, "profile")

                # 1. Single Photo delivery
                elif media_type == "photo":
                    await context.bot.send_chat_action(
                        chat_id=chat_id,
                        action=ChatAction.UPLOAD_DOCUMENT if force_document else ChatAction.UPLOAD_PHOTO,
                    )
                    file_path = result["file_path"]
                    caption = (
                        f"🖼️ <b>{html.escape(title[:100])}</b>\n\n"
                        f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                        f"▫️ <b>Size:</b> {filesize_mb:.1f} MB{get_promo_caption_footer()}"
                    )
                    photo_keyboard = get_media_post_keyboard(
                        vid_session_id=vid_session_id if is_video_link else None,
                        doc_session_id=None if force_document else vid_session_id,
                    )

                    send_as_doc = force_document or (filesize_mb > 9.5)
                    with open(file_path, "rb") as f:
                        try:
                            if send_as_doc:
                                await context.bot.send_document(
                                    chat_id=chat_id,
                                    document=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=photo_keyboard,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                            else:
                                await context.bot.send_photo(
                                    chat_id=chat_id,
                                    photo=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=photo_keyboard,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                        except Exception as e:
                            err_str = str(e).lower()
                            if "parse entities" in err_str:
                                f.seek(0)
                                plain_caption = f"🖼️ {title[:100]}\n\n▫️ Platform: {platform}\n▫️ Size: {filesize_mb:.1f} MB"
                                if send_as_doc:
                                    await context.bot.send_document(
                                        chat_id=chat_id,
                                        document=f,
                                        caption=plain_caption,
                                        reply_markup=photo_keyboard,
                                        read_timeout=300,
                                        write_timeout=300,
                                    )
                                else:
                                    await context.bot.send_photo(
                                        chat_id=chat_id,
                                        photo=f,
                                        caption=plain_caption,
                                        reply_markup=photo_keyboard,
                                        read_timeout=300,
                                        write_timeout=300,
                                    )
                            elif any(x in err_str for x in ("image_process_failed", "photo_invalid", "too big", "file is too big")):
                                logger.warning("send_photo rejected (%s); falling back to document", e)
                                f.seek(0)
                                await context.bot.send_document(
                                    chat_id=chat_id,
                                    document=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=photo_keyboard,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                            else:
                                raise
                    analytics.track_download(chat_id, platform, "photo")

                # 2. Multi-item album / carousel delivery (batched in groups of 10 with no item limit)
                elif media_type == "album":
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                    file_paths: List[Path] = result.get("file_paths", [])
                    item_count = len(file_paths)
                    caption = (
                        f"📸 <b>{html.escape(title[:100])}</b>\n\n"
                        f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                        f"▫️ <b>Items:</b> {item_count} files\n"
                        f"▫️ <b>Total Size:</b> {filesize_mb:.1f} MB{get_promo_caption_footer()}"
                    )
                    has_video_in_album = any(fp.suffix.lower() in VIDEO_EXTS for fp in file_paths)
                    album_kb = get_media_post_keyboard(vid_session_id if (has_video_in_album or is_video_link) else None)

                    for batch_start in range(0, len(file_paths), 10):
                        batch = file_paths[batch_start:batch_start + 10]
                        media = []
                        open_files = []
                        try:
                            for idx, fp in enumerate(batch):
                                fh = open(fp, "rb")
                                open_files.append(fh)
                                item_caption = caption if (batch_start == 0 and idx == 0) else None
                                if fp.suffix.lower() in VIDEO_EXTS:
                                    media.append(InputMediaVideo(media=fh, caption=item_caption, parse_mode=ParseMode.HTML))
                                else:
                                    media.append(InputMediaPhoto(media=fh, caption=item_caption, parse_mode=ParseMode.HTML))

                            try:
                                await context.bot.send_media_group(
                                    chat_id=chat_id,
                                    media=media,
                                    read_timeout=300,
                                    write_timeout=300,
                                )
                            except Exception as e:
                                err_str = str(e).lower()
                                if "parse entities" in err_str:
                                    plain_caption = f"📸 {title[:100]}\n\n▫️ Platform: {platform}\n▫️ Items: {item_count} files\n▫️ Total Size: {filesize_mb:.1f} MB"
                                    for item in media:
                                        item.parse_mode = None
                                        if item.caption:
                                            item.caption = plain_caption
                                        if hasattr(item.media, "seek"):
                                            item.media.seek(0)
                                    await context.bot.send_media_group(
                                        chat_id=chat_id,
                                        media=media,
                                        read_timeout=300,
                                        write_timeout=300,
                                    )
                                elif any(k in err_str for k in ("image_process_failed", "failed to send message", "photo_invalid", "too big")):
                                    logger.warning("send_media_group failed with %s; falling back to individual items...", e)
                                    for idx, fp in enumerate(batch):
                                        item_caption = caption if (batch_start == 0 and idx == 0) else None
                                        is_last_item = (batch_start + idx == item_count - 1)
                                        with open(fp, "rb") as item_fh:
                                            try:
                                                if fp.suffix.lower() in VIDEO_EXTS:
                                                    await context.bot.send_video(
                                                        chat_id=chat_id,
                                                        video=item_fh,
                                                        caption=item_caption,
                                                        parse_mode=ParseMode.HTML,
                                                        reply_markup=album_kb if is_last_item else None,
                                                    )
                                                elif fp.stat().st_size <= 9.5 * 1024 * 1024:
                                                    await context.bot.send_photo(
                                                        chat_id=chat_id,
                                                        photo=item_fh,
                                                        caption=item_caption,
                                                        parse_mode=ParseMode.HTML,
                                                        reply_markup=album_kb if is_last_item else None,
                                                    )
                                                else:
                                                    await context.bot.send_document(
                                                        chat_id=chat_id,
                                                        document=item_fh,
                                                        caption=item_caption,
                                                        reply_markup=album_kb if is_last_item else None,
                                                    )
                                            except Exception:
                                                item_fh.seek(0)
                                                await context.bot.send_document(
                                                    chat_id=chat_id,
                                                    document=item_fh,
                                                    caption=item_caption,
                                                    reply_markup=album_kb if is_last_item else None,
                                                )
                                else:
                                    raise
                        finally:
                            for fh in open_files:
                                fh.close()

                    if album_kb:
                        try:
                            await context.bot.send_message(
                                chat_id=chat_id,
                                text=(
                                    f"✨ <b>Download complete!</b>\n\n"
                                    f"📸 <b>{html.escape(title[:100])}</b>\n"
                                    f"▫️ <b>Platform:</b> {html.escape(platform)} ({item_count} files)\n"
                                    f"▫️ <b>Total Size:</b> {filesize_mb:.1f} MB{get_promo_caption_footer()}"
                                ),
                                reply_markup=album_kb,
                                parse_mode=ParseMode.HTML,
                            )
                        except Exception:
                            pass

                    analytics.track_download(chat_id, platform, "album")

                # 3. Document / ZIP Archive delivery (supports auto-split multi-part archives of any size)
                elif media_type == "document":
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)
                    file_path = result["file_path"]
                    doc_paths: List[Path] = result.get("file_paths") or [file_path]
                    is_split_doc = result.get("is_split", False) and len(doc_paths) > 1
                    file_ext = Path(file_path).suffix.lower()
                    is_media_file = file_ext in VIDEO_EXTS or file_ext in (".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac")
                    doc_keyboard = get_media_post_keyboard(vid_session_id if (is_video_link or is_media_file) else None)

                    for part_idx, dp in enumerate(doc_paths):
                        part_size_mb = Path(dp).stat().st_size / (1024 * 1024)
                        is_last = (part_idx == len(doc_paths) - 1)
                        promo_tail = get_promo_caption_footer() if is_last else ""
                        if is_split_doc:
                            part_caption = (
                                f"📦 <b>{html.escape(title[:85])}</b> (Part {part_idx + 1}/{len(doc_paths)})\n\n"
                                f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                                f"▫️ <b>Part Size:</b> {part_size_mb:.1f} MB (Total: {filesize_mb:.1f} MB){promo_tail}"
                            )
                            plain_caption = (
                                f"📦 {title[:85]} (Part {part_idx + 1}/{len(doc_paths)})\n\n"
                                f"▫️ Platform: {platform}\n▫️ Part Size: {part_size_mb:.1f} MB"
                            )
                        else:
                            part_caption = (
                                f"📦 <b>{html.escape(title[:100])}</b>\n\n"
                                f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                                f"▫️ <b>Size:</b> {filesize_mb:.1f} MB{promo_tail}"
                            )
                            plain_caption = f"📦 {title[:100]}\n\n▫️ Platform: {platform}\n▫️ Size: {filesize_mb:.1f} MB"
                        with open(dp, "rb") as f:
                            try:
                                await context.bot.send_document(
                                    chat_id=chat_id,
                                    document=f,
                                    caption=part_caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=doc_keyboard if is_last else None,
                                    read_timeout=1800,
                                    write_timeout=1800,
                                )
                            except Exception as e:
                                if "parse entities" in str(e).lower():
                                    f.seek(0)
                                    await context.bot.send_document(
                                        chat_id=chat_id,
                                        document=f,
                                        caption=plain_caption,
                                        reply_markup=doc_keyboard if is_last else None,
                                        read_timeout=1800,
                                        write_timeout=1800,
                                    )
                                else:
                                    raise
                    analytics.track_download(chat_id, platform, "document")

                # 4. Article / Webpage preview card
                elif media_type == "article":
                    file_path = result.get("file_path")
                    desc = result.get("description", "")
                    source_url = result.get("source_url") or target_url

                    caption = f"📰 <b>{html.escape(title[:120])}</b>"
                    if desc:
                        clean_desc = desc[:300] + ("..." if len(desc) > 300 else "")
                        caption += f"\n\n<i>{html.escape(clean_desc)}</i>"
                    caption += f"\n\n▫️ <b>Platform:</b> {html.escape(platform)}{get_promo_caption_footer()}"

                    article_buttons = []
                    if source_url and source_url.startswith("http"):
                        article_buttons.append([InlineKeyboardButton("📖 Read Full Article", url=source_url)])
                    promo_row = get_promo_buttons_row()
                    if promo_row:
                        article_buttons.append(promo_row)
                    article_keyboard = InlineKeyboardMarkup(article_buttons) if article_buttons else None

                    if file_path and Path(file_path).exists():
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_PHOTO)
                        with open(file_path, "rb") as f:
                            try:
                                await context.bot.send_photo(
                                    chat_id=chat_id,
                                    photo=f,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=article_keyboard,
                                    read_timeout=120,
                                    write_timeout=120,
                                )
                            except Exception as e:
                                if "parse entities" in str(e).lower():
                                    f.seek(0)
                                    plain_caption = f"📰 {title[:120]}\n\n{desc[:300]}\n\n▫️ Platform: {platform}"
                                    await context.bot.send_photo(
                                        chat_id=chat_id,
                                        photo=f,
                                        caption=plain_caption,
                                        reply_markup=article_keyboard,
                                        read_timeout=120,
                                        write_timeout=120,
                                    )
                                else:
                                    raise
                    else:
                        await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
                        await context.bot.send_message(
                            chat_id=chat_id,
                            text=caption,
                            parse_mode=ParseMode.HTML,
                            reply_markup=article_keyboard,
                            disable_web_page_preview=False,
                        )
                    analytics.track_download(chat_id, platform, "article")

                # 5. Single Video delivery
                else:
                    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VIDEO)
                    file_path = result["file_path"]
                    thumb_file = result.get("thumb_file")
                    width = result.get("width")
                    height = result.get("height")
                    is_comp = result.get("is_compressed", False)
                    is_split = result.get("is_split", False)
                    file_paths = result.get("file_paths", [file_path])

                    dur_formatted = format_duration(duration)
                    dur_line = f"\n▫️ <b>Duration:</b> {dur_formatted}" if dur_formatted else ""
                    plain_dur_line = f"\n▫️ Duration: {dur_formatted}" if dur_formatted else ""
                    comp_str = f"\n\n⚡ <i>Compressed to fit Telegram limit</i>" if is_comp else ""

                    # Quick action button & channel recommendation keyboard
                    post_keyboard = get_media_post_keyboard(vid_session_id)

                    thumb_handle = None
                    if thumb_file and Path(thumb_file).exists():
                        try:
                            thumb_handle = open(thumb_file, "rb")
                        except Exception:
                            thumb_handle = None

                    try:
                        upload_desc = f" ({len(file_paths)} parts)" if (is_split and len(file_paths) > 1) else ""
                        await status_msg.edit_text(
                            f"🚀 <b>Uploading to Telegram{upload_desc}...</b>\n\n"
                            f"▫️ <b>File:</b> {html.escape(title[:60])}\n"
                            f"▫️ <b>Size:</b> {filesize_mb:.1f} MB",
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception:
                        pass

                    try:
                        # Multi-part video delivery if auto-split was triggered (supports 2GB+ files!)
                        if is_split and len(file_paths) > 1:
                            total_parts = len(file_paths)
                            for part_idx, part_path in enumerate(file_paths):
                                part_size_mb = part_path.stat().st_size / (1024 * 1024)
                                is_last_part = (part_idx == total_parts - 1)
                                promo_tail = get_promo_caption_footer() if is_last_part else ""
                                part_caption = (
                                    f"🎬 <b>{html.escape(title[:85])}</b> (Part {part_idx + 1}/{total_parts})\n\n"
                                    f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                                    f"▫️ <b>Part Size:</b> {part_size_mb:.1f} MB (Total: {filesize_mb:.1f} MB)\n\n"
                                    f"✂️ <i>Auto-split 2GB+ video delivery • Seamless playback</i>{promo_tail}"
                                )
                                with open(part_path, "rb") as pf:
                                    try:
                                        await context.bot.send_video(
                                            chat_id=chat_id,
                                            video=pf,
                                            thumbnail=thumb_handle,
                                            caption=part_caption,
                                            parse_mode=ParseMode.HTML,
                                            supports_streaming=True,
                                            reply_markup=post_keyboard,
                                            read_timeout=1800,
                                            write_timeout=1800,
                                        )
                                    except Exception as e:
                                        err_str = str(e).lower()
                                        if "parse entities" in err_str:
                                            pf.seek(0)
                                            plain_part_caption = (
                                                f"🎬 {title[:85]} (Part {part_idx + 1}/{total_parts})\n\n"
                                                f"▫️ Platform: {platform}\n"
                                                f"▫️ Part Size: {part_size_mb:.1f} MB (Total: {filesize_mb:.1f} MB)\n\n"
                                                f"Auto-split 2GB+ video delivery"
                                            )
                                            await context.bot.send_video(
                                                chat_id=chat_id,
                                                video=pf,
                                                thumbnail=thumb_handle,
                                                caption=plain_part_caption,
                                                supports_streaming=True,
                                                reply_markup=post_keyboard,
                                                read_timeout=1800,
                                                write_timeout=1800,
                                            )
                                        elif any(x in err_str for x in ("entity too large", "too large", "413")):
                                            logger.warning("Split part %d rejected with %s; performing emergency sub-split...", part_idx + 1, e)
                                            sub_parts = downloader._split_video_into_parts(
                                                part_path,
                                                part_path.parent,
                                                target_part_size_mb=25.0,
                                            )
                                            if len(sub_parts) > 1:
                                                for sub_idx, sub_path in enumerate(sub_parts):
                                                    sub_caption = f"{part_caption} ({sub_idx + 1}/{len(sub_parts)})"
                                                    with open(sub_path, "rb") as sub_f:
                                                        await context.bot.send_video(
                                                            chat_id=chat_id,
                                                            video=sub_f,
                                                            thumbnail=thumb_handle,
                                                            caption=sub_caption,
                                                            parse_mode=ParseMode.HTML,
                                                            supports_streaming=True,
                                                            read_timeout=1800,
                                                            write_timeout=1800,
                                                        )
                                            else:
                                                pf.seek(0)
                                                await context.bot.send_document(
                                                    chat_id=chat_id,
                                                    document=pf,
                                                    caption=part_caption,
                                                    parse_mode=ParseMode.HTML,
                                                    read_timeout=1800,
                                                    write_timeout=1800,
                                                )
                                        elif "image_process_failed" in err_str or "video" in err_str:
                                            pf.seek(0)
                                            await context.bot.send_document(
                                                chat_id=chat_id,
                                                document=pf,
                                                caption=part_caption,
                                                parse_mode=ParseMode.HTML,
                                                reply_markup=post_keyboard,
                                                read_timeout=1800,
                                                write_timeout=1800,
                                            )
                                        else:
                                            raise
                                    if thumb_handle and hasattr(thumb_handle, "seek"):
                                        thumb_handle.seek(0)
                        else:
                            caption = (
                                f"🎬 <b>{html.escape(title[:100])}</b>\n\n"
                                f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                                f"▫️ <b>Size:</b> {filesize_mb:.1f} MB{dur_line}{comp_str}{get_promo_caption_footer()}"
                            )

                            with open(file_path, "rb") as f:
                                try:
                                    await context.bot.send_video(
                                        chat_id=chat_id,
                                        video=f,
                                        thumbnail=thumb_handle,
                                        duration=int(duration) if duration else None,
                                        width=width,
                                        height=height,
                                        caption=caption,
                                        parse_mode=ParseMode.HTML,
                                        supports_streaming=True,
                                        reply_markup=post_keyboard,
                                        read_timeout=1800,
                                        write_timeout=1800,
                                    )
                                except Exception as e:
                                    err_str = str(e).lower()
                                    if "parse entities" in err_str:
                                        f.seek(0)
                                        if thumb_handle and hasattr(thumb_handle, "seek"):
                                            thumb_handle.seek(0)
                                        plain_caption = (
                                            f"🎬 {title[:100]}\n\n"
                                            f"▫️ Platform: {platform}\n"
                                            f"▫️ Size: {filesize_mb:.1f} MB{plain_dur_line}"
                                        )
                                        await context.bot.send_video(
                                            chat_id=chat_id,
                                            video=f,
                                            thumbnail=thumb_handle,
                                            duration=int(duration) if duration else None,
                                            width=width,
                                            height=height,
                                            caption=plain_caption,
                                            supports_streaming=True,
                                            reply_markup=post_keyboard,
                                            read_timeout=1800,
                                            write_timeout=1800,
                                        )
                                    elif any(x in err_str for x in ("entity too large", "too large", "413")):
                                        logger.warning("Video rejected with %s; performing automatic emergency split...", e)
                                        split_dir = Path(dir_path) if dir_path else Path(file_path).parent
                                        split_parts = downloader._split_video_into_parts(
                                            Path(file_path),
                                            split_dir,
                                            target_part_size_mb=44.0,
                                            duration=duration,
                                        )
                                        if len(split_parts) > 1:
                                            total_parts = len(split_parts)
                                            for part_idx, part_path in enumerate(split_parts):
                                                part_size_mb = part_path.stat().st_size / (1024 * 1024)
                                                part_caption = (
                                                    f"🎬 <b>{html.escape(title[:85])}</b> (Part {part_idx + 1}/{total_parts})\n\n"
                                                    f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                                                    f"▫️ <b>Part Size:</b> {part_size_mb:.1f} MB\n\n"
                                                    f"✂️ <i>Auto-split video delivery</i>"
                                                )
                                                if thumb_handle and hasattr(thumb_handle, "seek"):
                                                    thumb_handle.seek(0)
                                                is_last_part = (part_idx == total_parts - 1)
                                                part_kb = post_keyboard if is_last_part else None
                                                with open(part_path, "rb") as pf:
                                                    try:
                                                        await context.bot.send_video(
                                                            chat_id=chat_id,
                                                            video=pf,
                                                            thumbnail=thumb_handle,
                                                            caption=part_caption,
                                                            parse_mode=ParseMode.HTML,
                                                            supports_streaming=True,
                                                            reply_markup=part_kb,
                                                            read_timeout=1800,
                                                            write_timeout=1800,
                                                        )
                                                    except Exception as split_err:
                                                        logger.warning("Error sending split part %d as video (%s); trying document...", part_idx + 1, split_err)
                                                        pf.seek(0)
                                                        await context.bot.send_document(
                                                            chat_id=chat_id,
                                                            document=pf,
                                                            caption=part_caption,
                                                            parse_mode=ParseMode.HTML,
                                                            reply_markup=part_kb,
                                                            read_timeout=1800,
                                                            write_timeout=1800,
                                                        )
                                        else:
                                            raise DownloaderError(
                                                f"File is too large for Telegram ({filesize_mb:.1f} MB exceeds {config.MAX_FILE_SIZE_MB:.0f} MB upload limit). "
                                                "Run a Local Bot API server to upload up to 2 GB."
                                            )
                                    else:
                                        raise
                    finally:
                        if thumb_handle:
                            thumb_handle.close()

                    analytics.track_download(chat_id, platform, "video")

                # Cleanup temp files
                if dir_path:
                    downloader.cleanup(dir_path)
                try:
                    await status_msg.delete()
                except Exception:
                    pass

            except asyncio.CancelledError:
                logger.info("Download task for chat %s was cancelled via /stop.", chat_id)
                try:
                    await status_msg.edit_text("🛑 <b>Download Stopped:</b> Task was cancelled.", parse_mode=ParseMode.HTML)
                except Exception:
                    pass
                raise
            except DownloaderError as e:
                logger.error(f"Download error: {e}")
                raw_err = str(e)
                if platform == "Instagram" and any(x in raw_err.lower() for x in ("requires authentication", "empty media response", "api is not granting access", "redirect to login", "login", "sign in", "unauthorized", "checkpoint", "require_login", "rate limit")):
                    help_note = (
                        "\n\n💡 <b>Instagram Authentication Notice:</b>\n"
                        "Instagram requires an active account session to access this post from automated servers.\n\n"
                        "<b>How to enable Instagram downloads:</b>\n"
                        "1. Export your Instagram cookies using the <b>Get cookies.txt LOCALLY</b> browser extension.\n"
                        "2. Send the <code>cookies.txt</code> file directly in chat or use <code>/cookies</code> (or set <code>INSTAGRAM_COOKIES</code> in <code>.env</code>)."
                    )
                elif platform == "YouTube" and any(x in raw_err.lower() for x in ("blocked", "sign in", "bot", "cookies", "youtube_proxy")):
                    help_note = (
                        "\n\n💡 <b>YouTube IP Bypass Tip:</b> Upload fresh cookies via <code>/cookies</code> "
                        "or configure <code>YOUTUBE_PROXY</code> / <code>COBALT_API_URL</code> in environment variables."
                    )
                elif platform != "Reddit" and any(x in raw_err.lower() for x in ("login required", "sign in", "bot detection", "confirm you're not a bot", "ndus", "appicrypt", "terabox links require", "diskwala links are protected")):
                    help_note = (
                        "\n\n💡 <b>Configuration / Auth Notice:</b> This platform requires a valid session or API key. "
                        "Admin can upload an updated <code>cookies.txt</code> using <code>/cookies</code> or configure credentials in <code>.env</code>."
                    )
                elif any(x in raw_err.lower() for x in ("too large", "limit", "exceeds")):
                    active_max = config.get_max_upload_mb()
                    help_note = (
                        f"\n\n📦 <b>Size Limit Notice:</b> Current upload limit is {active_max:.0f}MB. "
                        "To upload files up to 2,000MB (2 GB), configure a Local Bot API server in <code>.env</code>."
                    )
                else:
                    help_note = f"\n\n💬 <i>Need help? Contact developer <a href=\"{config.ADMIN_LINK}\">{config.ADMIN_USERNAME}</a>.</i>"

                error_text = f"❌ <b>Download Failed:</b>\n{html.escape(raw_err)}{help_note}"
                await _send_or_edit_error(status_msg, context, chat_id, error_text)
            except Exception as e:
                logger.exception("Unexpected error sending media")
                raw_err = str(e)
                if "image_process_failed" in raw_err.lower():
                    friendly_err = "Telegram rejected image format rendering. Please try again."
                elif any(x in raw_err.lower() for x in ("file is too big", "too large", "entity too large", "413")):
                    active_max = config.get_max_upload_mb()
                    friendly_err = f"File exceeds Telegram's {active_max:.0f}MB upload limit. Run a Local Bot API server to unlock 2,000MB (2 GB)."
                else:
                    friendly_err = html.escape(raw_err)

                error_text = (
                    f"❌ <b>Error uploading media:</b> {friendly_err}\n\n"
                    f"💬 <i>Contact developer <a href=\"{config.ADMIN_LINK}\">{config.ADMIN_USERNAME}</a> for assistance.</i>"
                )
                await _send_or_edit_error(status_msg, context, chat_id, error_text)

    elif action == "audio":
            try:
                await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VOICE)
            except Exception:
                pass

            try:
                result = await downloader.download_audio(
                    url=target_url,
                    progress_callback=tracker.on_progress,
                )
                file_path = result["file_path"]
                thumb_file = result.get("thumb_file")
                dir_path = result["dir_path"]
                title = result.get("title", "Audio")
                uploader = result.get("uploader", "Unknown")
                duration = result.get("duration", 0)
                filesize_mb = result.get("filesize_mb", 0)

                thumb_handle = None
                if thumb_file and Path(thumb_file).exists():
                    thumb_handle = open(thumb_file, "rb")

                dur_formatted = format_duration(duration)
                dur_line = f"\n▫️ <b>Duration:</b> {dur_formatted}" if dur_formatted else ""
                plain_dur_line = f"\n▫️ Duration: {dur_formatted}" if dur_formatted else ""

                caption = (
                    f"🎵 <b>{html.escape(title[:100])}</b>\n\n"
                    f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                    f"▫️ <b>Format:</b> MP3 (192 kbps)\n"
                    f"▫️ <b>Size:</b> {filesize_mb:.1f} MB{dur_line}{get_promo_caption_footer()}"
                )
                audio_keyboard = get_media_post_keyboard()

                try:
                    await status_msg.edit_text(
                        f"🚀 <b>Uploading Audio to Telegram...</b>\n\n"
                        f"▫️ <b>File:</b> {html.escape(title[:60])}\n"
                        f"▫️ <b>Size:</b> {filesize_mb:.1f} MB",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception:
                    pass

                audio_paths: List[Path] = result.get("file_paths") or [file_path]
                is_split_audio = result.get("is_split", False) and len(audio_paths) > 1
                try:
                    for part_idx, ap in enumerate(audio_paths):
                        part_size_mb = Path(ap).stat().st_size / (1024 * 1024)
                        if is_split_audio:
                            part_caption = (
                                f"🎵 <b>{html.escape(title[:85])}</b> (Part {part_idx + 1}/{len(audio_paths)})\n\n"
                                f"▫️ <b>Platform:</b> {html.escape(platform)}\n"
                                f"▫️ <b>Format:</b> MP3 (192 kbps)\n"
                                f"▫️ <b>Part Size:</b> {part_size_mb:.1f} MB (Total: {filesize_mb:.1f} MB){dur_line}"
                            )
                            plain_part_caption = (
                                f"🎵 {title[:85]} (Part {part_idx + 1}/{len(audio_paths)})\n\n"
                                f"▫️ Platform: {platform}\n"
                                f"▫️ Format: MP3 (192 kbps)\n"
                                f"▫️ Part Size: {part_size_mb:.1f} MB{plain_dur_line}"
                            )
                        else:
                            part_caption = caption
                            plain_part_caption = (
                                f"🎵 {title[:100]}\n\n"
                                f"▫️ Platform: {platform}\n"
                                f"▫️ Format: MP3 (192 kbps)\n"
                                f"▫️ Size: {filesize_mb:.1f} MB{plain_dur_line}"
                            )
                        if thumb_handle and hasattr(thumb_handle, "seek"):
                            thumb_handle.seek(0)
                        try:
                            with open(ap, "rb") as f:
                                await context.bot.send_audio(
                                    chat_id=chat_id,
                                    audio=f,
                                    thumbnail=thumb_handle,
                                    title=f"{title} (Part {part_idx + 1})" if is_split_audio else title,
                                    performer=uploader,
                                    duration=int(duration) if (duration and not is_split_audio) else None,
                                    caption=part_caption,
                                    parse_mode=ParseMode.HTML,
                                    reply_markup=audio_keyboard,
                                    read_timeout=600,
                                    write_timeout=600,
                                )
                        except Exception as e:
                            if "parse entities" in str(e).lower():
                                if thumb_handle and hasattr(thumb_handle, "seek"):
                                    thumb_handle.seek(0)
                                with open(ap, "rb") as f:
                                    await context.bot.send_audio(
                                        chat_id=chat_id,
                                        audio=f,
                                        thumbnail=thumb_handle,
                                        title=f"{title} (Part {part_idx + 1})" if is_split_audio else title,
                                        performer=uploader,
                                        duration=int(duration) if (duration and not is_split_audio) else None,
                                        caption=plain_part_caption,
                                        reply_markup=audio_keyboard,
                                        read_timeout=600,
                                        write_timeout=600,
                                    )
                            else:
                                raise
                finally:
                    if thumb_handle:
                        thumb_handle.close()

                analytics.track_download(chat_id, platform, "audio")

                # Cleanup temp files
                if dir_path:
                    downloader.cleanup(dir_path)
                try:
                    await status_msg.delete()
                except Exception:
                    pass

            except asyncio.CancelledError:
                logger.info("Download task for chat %s was cancelled via /stop.", chat_id)
                try:
                    await status_msg.edit_text("🛑 <b>Download Stopped:</b> Task was cancelled.", parse_mode=ParseMode.HTML)
                except Exception:
                    pass
                raise
            except DownloaderError as e:
                logger.error(f"Audio download error: {e}")
                err_text = (
                    f"❌ <b>Audio Extraction Failed:</b>\n{html.escape(str(e))}\n\n"
                    f"💬 <i>Contact developer <a href=\"{config.ADMIN_LINK}\">{config.ADMIN_USERNAME}</a>.</i>"
                )
                await _send_or_edit_error(status_msg, context, chat_id, err_text)
            except Exception as e:
                logger.exception("Unexpected error sending audio")
                err_text = (
                    f"❌ <b>Error uploading audio:</b> {html.escape(str(e))}\n\n"
                    f"💬 <i>Contact developer <a href=\"{config.ADMIN_LINK}\">{config.ADMIN_USERNAME}</a> for assistance.</i>"
                )
                await _send_or_edit_error(status_msg, context, chat_id, err_text)


def _extract_reply_or_arg_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    """Extract command arguments, falling back to a replied message's text or caption."""
    if context.args:
        return " ".join(context.args).strip()
    msg = update.effective_message
    if msg and msg.reply_to_message:
        return (msg.reply_to_message.text or msg.reply_to_message.caption or "").strip()
    return ""


def _build_initial_status_text(target_url: str, platform: str, resolution: Optional[int] = None) -> str:
    """Create a contextual initial status banner before starting a download."""
    link_type = detect_link_type(target_url)
    clean_url_lower = target_url.lower()
    is_profile_link = link_type == "profile" or is_profile_url(target_url)
    is_video_link = not is_profile_link and (
        link_type == "video"
        or any(v_kw in clean_url_lower for v_kw in ("/reel/", "/reels/", "/tv/", "/video/", "/watch", "v.redd.it", "tiktok.com", "youtu", "/shorts/"))
    )
    res_tag = f" ({resolution}p)" if (resolution and resolution > 0) else ""

    if is_profile_link:
        return f"👤 <b>Fetching {html.escape(platform)} profile picture...</b>"
    if is_video_link:
        return f"🎬 <b>Fetching video{res_tag} from {html.escape(platform)}...</b>"
    if link_type == "image":
        return f"⚡ <b>Fetching image from {html.escape(platform)}...</b>"
    if link_type == "audio":
        return f"⏳ <b>Extracting audio from {html.escape(platform)}...</b>"
    if link_type == "document":
        return f"📦 <b>Downloading file from {html.escape(platform)}...</b>"
    if link_type == "article":
        return f"📰 <b>Reading article from {html.escape(platform)}...</b>"
    return f"⚡ <b>Connecting to {html.escape(platform)}...</b>"


async def _dispatch_url_download(
    message,
    target_url: str,
    context: ContextTypes.DEFAULT_TYPE,
    resolution: Optional[int] = None,
) -> None:
    """Send status bubble with inline Stop control and execute download for one URL."""
    platform = detect_platform(target_url)
    status_text = _build_initial_status_text(target_url, platform, resolution=resolution)
    status_msg = await message.reply_text(
        status_text,
        reply_markup=_stop_button_markup(),
        parse_mode=ParseMode.HTML,
    )
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=target_url,
        platform=platform,
        action="media",
        context=context,
        user_id=message.from_user.id if message.from_user else message.chat.id,
        resolution=resolution,
    )


async def download_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /dl and /download commands (supports optional resolution like '/dl 720 <url>' & replies)."""
    if not await check_user_auth(update, context):
        return

    message = update.effective_message
    if not message:
        return

    raw_input = _extract_reply_or_arg_text(update, context)
    resolution: Optional[int] = None
    tokens = raw_input.split()
    if tokens and tokens[0].rstrip("pP").isdigit():
        val = int(tokens[0].rstrip("pP"))
        if val in (144, 240, 360, 480, 720, 1080, 1440, 2160):
            resolution = val

    urls = find_urls(raw_input)
    if not urls:
        await message.reply_text(
            "📥 <b>Download Command Usage:</b>\n\n"
            "• <code>/dl &lt;url&gt;</code> — Download in full original quality\n"
            "• <code>/dl 720 &lt;url&gt;</code> — Request target resolution (e.g. <code>360</code>, <code>720</code>, <code>1080</code>)\n"
            "• <i>Or reply to any message containing a link with <code>/dl</code>!</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    await _dispatch_url_download(message, urls[0], context, resolution=resolution)


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Extract links from messages/captions (up to 3 per message) or handles and trigger download."""
    if not await check_user_auth(update, context):
        return

    message = update.effective_message
    if not message:
        return

    text = (message.text or message.caption or "").strip()
    if not text:
        return

    urls = list(dict.fromkeys(find_urls(text)))
    if not urls:
        # Check if the user sent a profile username/handle, e.g. "@cristiano" or "ig:cristiano" or "github torvalds"
        parsed_pfp = parse_profile_input(text)
        if parsed_pfp:
            plat, uname, can_url = parsed_pfp
            status_msg = await message.reply_text(
                f"👤 <b>Fetching {html.escape(plat)} profile picture for @{html.escape(uname)}...</b>",
                reply_markup=_stop_button_markup(),
                parse_mode=ParseMode.HTML,
            )
            await execute_download(
                chat_id=message.chat.id,
                status_msg=status_msg,
                target_url=can_url,
                platform=plat,
                action="media",
                context=context,
                user_id=message.from_user.id if message.from_user else message.chat.id,
            )
        return

    max_batch = 3
    selected_urls = urls[:max_batch]
    if len(urls) > max_batch:
        await message.reply_text(
            f"ℹ️ <i>Found {len(urls)} links; processing the first {max_batch} links now.</i>",
            parse_mode=ParseMode.HTML,
        )

    await asyncio.gather(*[
        _dispatch_url_download(message, u, context) for u in selected_urls
    ])


async def button_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle callback queries (MP3 extraction, admin contact, help, and stats)."""
    query = update.callback_query
    if not query or not query.data:
        return

    data = query.data
    user = update.effective_user
    user_id = user.id if user else 0

    # Handle membership verification before the normal auth gate.
    if data == "check_membership":
        if await require_channel_membership(update, context):
            await query.answer("✅ Membership verified! Welcome aboard.", show_alert=True)
            await start_command(update, context)
        else:
            channel_name = config.FORCE_SUB_CHANNEL or "@Bootscreen"
            await query.answer(f"Please join {channel_name} first, then tap again!", show_alert=True)
        return

    if not await check_user_auth(update, context):
        return

    await query.answer()

    # 0. Inline Stop Active Downloads
    if data == "stop_active":
        chat_id = update.effective_chat.id if update.effective_chat else user_id
        cancelled = cancel_user_tasks(user_id)
        if chat_id != user_id:
            cancelled += cancel_user_tasks(chat_id)
        try:
            await query.edit_message_text(
                f"🛑 <b>Stopped!</b> Cancelled <code>{cancelled}</code> active task(s).",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass
        return

    # Show Changelog (Admin only)
    if data == "show_changelog":
        if not config.is_admin(user):
            await query.answer("⛔ Access denied: This information is reserved for bot administrators.", show_alert=True)
            return
        await query.message.reply_text(get_changelog_text(), parse_mode=ParseMode.HTML)
        return

    # Navigation callbacks: Start, Help, Admin, Server Status
    if data == "open_start":
        bot_username = context.bot.username if (context.bot and context.bot.username) else ""
        text, keyboard = _build_start_view(user, bot_username)
        await query.message.reply_text(
            text,
            reply_markup=keyboard,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return

    if data == "open_admin":
        admin_text, keyboard = _build_admin_support_view()
        await query.message.reply_text(
            admin_text,
            reply_markup=keyboard,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return

    if data == "open_help":
        await help_command(update, context)
        return

    if data == "open_server":
        await server_status_command(update, context)
        return

    if data == "open_channels":
        await channels_command(update, context)
        return

    # 3. Refresh Analytics Dashboard
    if data == "refresh_stats":
        text, keyboard = _build_stats_view(update.effective_user)
        try:
            await query.edit_message_text(
                text,
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
        except Exception:
            pass
        return

    # 5. Download Buttons: format -> dl:<action>:<session_id> or doc_<session_id>
    if data.startswith("doc_"):
        action_tag = "doc"
        session_id = data[4:]
    elif data.startswith("dl:"):
        parts = data.split(":")
        if len(parts) < 3:
            return
        action_tag = parts[1]
        session_id = parts[2]
    else:
        return

    session = url_sessions.get(session_id)
    if not session:
        await query.edit_message_text(
            "⚠️ <i>This download session has expired. Please paste the link again!</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    # Cancel button
    if action_tag == "can":
        url_sessions.pop(session_id, None)
        await query.edit_message_text("❌ <i>Download cancelled.</i>", parse_mode=ParseMode.HTML)
        return

    target_url = session["url"]
    platform = session["platform"]
    chat_id = update.effective_chat.id

    # Audio extraction (MP3)
    if action_tag == "aud":
        status_msg = await query.message.reply_text(
            f"⏳ <b>Extracting MP3 audio from {html.escape(platform)}...</b>",
            parse_mode=ParseMode.HTML,
        )
        await execute_download(
            chat_id=chat_id,
            status_msg=status_msg,
            target_url=target_url,
            platform=platform,
            action="audio",
            context=context,
            user_id=user_id,
        )

    # Full HD Document delivery (uncompressed)
    elif action_tag == "doc":
        stored_path = session.get("file_path")
        if stored_path and Path(stored_path).exists():
            await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_DOCUMENT)
            doc_caption = (
                f"📁 <b>Full-Resolution File (Original Quality)</b>\n"
                f"▫️ <b>Platform:</b> {html.escape(platform)}{get_promo_caption_footer()}"
            )
            with open(stored_path, "rb") as f:
                await query.message.reply_document(
                    document=f,
                    caption=doc_caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=get_media_post_keyboard(),
                    read_timeout=300,
                    write_timeout=300,
                )
        else:
            status_msg = await query.message.reply_text(
                f"⏳ <b>Fetching full-resolution HD document for {html.escape(platform)}...</b>",
                parse_mode=ParseMode.HTML,
            )
            await execute_download(
                chat_id=chat_id,
                status_msg=status_msg,
                target_url=target_url,
                platform=platform,
                action="media",
                context=context,
                user_id=user_id,
                force_document=True,
                resolution=session.get("resolution"),
            )


async def audio_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /mp3 and /audio commands (supports inline args or replying to a message)."""
    if not await check_user_auth(update, context):
        return

    message = update.effective_message
    if not message:
        return

    text = _extract_reply_or_arg_text(update, context)
    urls = find_urls(text)
    if not urls:
        await message.reply_text(
            "💡 <b>Usage:</b> <code>/mp3 &lt;url&gt;</code>\n"
            "Example: <code>/mp3 https://youtu.be/dQw4w9WgXcQ</code>\n"
            "<i>Or reply to a message containing a link with <code>/mp3</code>!</i>",
            parse_mode=ParseMode.HTML,
        )
        return

    target_url = urls[0]
    platform = detect_platform(target_url)

    status_msg = await message.reply_text(
        f"⏳ Extracting MP3 audio from <b>{html.escape(platform)}</b>...",
        reply_markup=_stop_button_markup(),
        parse_mode=ParseMode.HTML,
    )
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=target_url,
        platform=platform,
        action="audio",
        context=context,
        user_id=message.from_user.id if message.from_user else message.chat.id,
    )


async def profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /profile, /pfp, and /avatar commands (supports args or replying to a message)."""
    if not await check_user_auth(update, context):
        return

    message = update.effective_message
    if not message:
        return

    query_str = _extract_reply_or_arg_text(update, context)
    if not query_str:
        await message.reply_text(
            "👤 <b>Profile Picture Downloader (HD)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "Download full-resolution profile pictures & avatars from 8+ platforms:\n\n"
            "💡 <b>Usage Examples:</b>\n"
            "• <code>/pfp https://instagram.com/cristiano</code>\n"
            "• <code>/pfp instagram cristiano</code>\n"
            "• <code>/pfp github torvalds</code>\n"
            "• <code>/pfp x elonmusk</code>\n"
            "• <code>/pfp @cristiano</code>\n"
            "• <code>/pfp t.me/durov</code>\n\n"
            "<i>You can also paste any profile link directly or reply with /pfp!</i>",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
        return

    parsed = parse_profile_input(query_str)
    if not parsed:
        await message.reply_text(
            "⚠️ <b>Could not recognize profile or username.</b>\n\n"
            "Please provide a profile link or platform name with username:\n"
            "• Example: <code>/pfp instagram cristiano</code>\n"
            "• Example: <code>/pfp https://github.com/torvalds</code>",
            parse_mode=ParseMode.HTML,
        )
        return

    platform, username, canonical_url = parsed
    target_url = canonical_url or query_str

    status_msg = await message.reply_text(
        f"👤 <b>Fetching {html.escape(platform)} profile picture for @{html.escape(username)}...</b>",
        reply_markup=_stop_button_markup(),
        parse_mode=ParseMode.HTML,
    )
    await execute_download(
        chat_id=message.chat.id,
        status_msg=status_msg,
        target_url=target_url,
        platform=platform,
        action="media",
        context=context,
        user_id=message.from_user.id if message.from_user else message.chat.id,
    )


async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /stop and /cancel - Stop current download tasks and clear pending sessions."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    chat_id = update.effective_chat.id

    # 1. Cancel active background download tasks
    cancelled = cancel_user_tasks(user.id)
    if chat_id != user.id:
        cancelled += cancel_user_tasks(chat_id)

    # 2. Clear any pending download sessions
    cleared_sessions = 0
    to_remove = [sid for sid, d in url_sessions.items() if d.get("user_id") in (user.id, chat_id)]
    for sid in to_remove:
        url_sessions.pop(sid, None)
        cleared_sessions += 1

    if cancelled > 0 or cleared_sessions > 0:
        text = (
            "🛑 <b>Downloads Stopped</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            f"• ⏹️ <b>Active Tasks Cancelled:</b> <code>{cancelled}</code>\n"
            f"• 🗑️ <b>Pending Sessions Cleared:</b> <code>{cleared_sessions}</code>\n\n"
            "✅ All current activities have been stopped successfully.\n"
            "💡 <i>Send any media link or /start whenever you are ready!</i>"
        )
    else:
        text = (
            "🛑 <b>No Active Downloads</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            "You have no downloads running or pending right now.\n\n"
            "💡 <i>Send any video, photo, or music link to begin!</i>"
        )

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📖 Help", callback_data="open_help"),
            InlineKeyboardButton("💬 Contact Admin", url=config.ADMIN_LINK),
        ]
    ])
    await update.effective_message.reply_text(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /ping command: check bot response latency and server status."""
    if not await check_user_auth(update, context):
        return

    start_time = time.time()
    msg = await update.effective_message.reply_text("🏓 <i>Pinging...</i>", parse_mode=ParseMode.HTML)
    latency_ms = int((time.time() - start_time) * 1000)

    active_downloads = get_active_downloads_count()

    ping_text = (
        "🏓 <b>Pong! Server Status: Operational</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"⚡ <b>Latency:</b> <code>{latency_ms} ms</code>\n"
        f"⏱️ <b>Uptime:</b> <code>{analytics.format_uptime()}</code>\n"
        f"🔄 <b>Active Downloads:</b> <code>{active_downloads} / {MAX_CONCURRENT_DOWNLOADS}</code>\n"
        f"📦 <b>Max Single Upload:</b> <code>{config.get_max_upload_mb():.0f} MB</code>\n"
        f"🤖 <b>Version:</b> <code>v{config.BOT_VERSION}</code>\n\n"
        "<i>All download & relay pipelines running smoothly.</i>"
    )
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Stats", callback_data="refresh_stats"),
            InlineKeyboardButton("🚀 Server", callback_data="open_server"),
        ],
        [InlineKeyboardButton("💬 Contact Admin", url=config.ADMIN_LINK)],
    ])
    await msg.edit_text(ping_text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


async def server_status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /server and /api - Show Local Telegram Bot API server status and unlimited capabilities."""
    if not await check_user_auth(update, context):
        return

    import local_api_manager
    status = local_api_manager.get_local_api_status()
    is_local = bool(config.LOCAL_BOT_API_URL and status.get("is_running"))
    active_max_mb = config.get_max_upload_mb()

    mode_title = "🌐 Local Telegram Bot API (2,000 MB / 2 GB Mode)" if is_local else "☁️ Cloud Telegram API (50 MB + Auto-Split)"
    status_icon = "🟢 ACTIVE" if is_local else "🟡 CLOUD DEFAULT"
    limit_note = " (2.0 GB)" if active_max_mb >= 1000 else " (50 MB)"

    engine_ver = status.get("version") or f"v{config.BOT_VERSION}"
    text = (
        f"🚀 <b>Bot API Server Status:</b> <code>{status_icon}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"▫️ <b>Current Architecture:</b> {mode_title}\n"
        f"▫️ <b>Max Single Upload:</b> <code>{active_max_mb:.0f} MB</code>{limit_note}\n"
        f"▫️ <b>Local Zero-Copy Transfer:</b> <code>{'Enabled' if config.LOCAL_BOT_API_LOCAL_MODE else 'Disabled'}</code>\n"
        f"▫️ <b>Auto-Split Engine:</b> <code>{'Enabled (Video, Audio, Archives, 50-item Albums)' if config.AUTO_SPLIT_OVERSIZED_VIDEOS else 'Disabled'}</code>\n"
        f"▫️ <b>YouTube IP Bypass:</b> <code>BotGuard POT • pytubefix • Cobalt • Piped • Invidious</code>\n"
        f"▫️ <b>API Server Endpoint:</b> <code>{html.escape(config.LOCAL_BOT_API_URL or 'https://api.telegram.org')}</code>\n"
        f"▫️ <b>Engine Version:</b> <code>{html.escape(engine_ver)}</code>\n\n"
        "💡 <b>Zero Size Ceilings:</b>\n"
        "Oversized videos, MP3s, archives, and multi-slide albums of ANY size are automatically split or batched cleanly!"
    )
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Stats", callback_data="refresh_stats"),
            InlineKeyboardButton("🏠 Main Menu", callback_data="open_start"),
        ],
        [InlineKeyboardButton("💬 Contact Developer", url=config.ADMIN_LINK)],
    ])
    await update.effective_message.reply_text(text, reply_markup=keyboard, parse_mode=ParseMode.HTML)


async def clean_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /clean and /clearcache - Admin command to purge temporary downloaded files."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if not config.is_admin(user):
        await update.effective_message.reply_text(
            "⛔ <b>Access Denied:</b> This command is restricted to the bot admin.",
            parse_mode=ParseMode.HTML,
        )
        return

    status_msg = await update.effective_message.reply_text("🧹 <i>Scanning for leftover cache files...</i>", parse_mode=ParseMode.HTML)

    download_dir = Path(downloader.download_dir)
    freed_bytes = 0
    deleted_files = 0
    deleted_dirs = 0

    if download_dir.exists():
        import shutil
        for item in download_dir.iterdir():
            try:
                if item.is_file():
                    freed_bytes += item.stat().st_size
                    item.unlink()
                    deleted_files += 1
                elif item.is_dir():
                    for sub in item.rglob("*"):
                        if sub.is_file():
                            freed_bytes += sub.stat().st_size
                    shutil.rmtree(item, ignore_errors=True)
                    deleted_dirs += 1
            except Exception as e:
                logger.warning(f"Could not remove {item}: {e}")

    freed_mb = freed_bytes / (1024 * 1024)
    await status_msg.edit_text(
        f"✅ <b>Cache Cleanup Complete!</b>\n\n"
        f"• 🗑️ <b>Files Deleted:</b> <code>{deleted_files}</code>\n"
        f"• 📁 <b>Folders Purged:</b> <code>{deleted_dirs}</code>\n"
        f"• 💾 <b>Disk Space Freed:</b> <code>{freed_mb:.2f} MB</code>",
        parse_mode=ParseMode.HTML,
    )


def _format_cookies_updated_msg(st: Dict[str, Any]) -> str:
    """Build shared confirmation text after saving updated cookies."""
    return (
        f"✅ <b>Cookies Updated Successfully!</b>\n\n"
        f"• <b>Total Cookies:</b> <code>{st.get('total_cookies', 0)}</code>\n"
        f"• <b>YouTube Cookies:</b> <code>{st.get('youtube_cookies', 0)}</code>\n"
        f"• <b>Instagram Cookies:</b> <code>{st.get('instagram_cookies', 0)}</code>\n"
        f"• <b>TeraBox Cookies:</b> <code>{st.get('terabox_cookies', 0)}</code>\n"
        f"• <b>Saved to:</b> <code>{html.escape(str(st.get('path')))}</code>\n\n"
        f"🎉 The bot is now using your updated cookies for all downloads!"
    )


async def cookies_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /cookies - Admin diagnostic command to check YouTube and platform cookies status, or /cookies clear."""
    if not await check_user_auth(update, context):
        return

    user = update.effective_user
    if not config.is_admin(user):
        await update.effective_message.reply_text(
            "⛔ <b>Access Denied:</b> This command is restricted to the bot admin.",
            parse_mode=ParseMode.HTML,
        )
        return

    # Check if admin provided arguments (e.g. /cookies clear or /cookies <raw text>)
    if context.args:
        arg_lower = context.args[0].lower()
        if arg_lower in ("clear", "delete", "reset", "remove"):
            config.delete_cookies_file()
            await update.effective_message.reply_text(
                "🗑️ <b>Cookies Cleared!</b>\n\n"
                "The saved <code>cookies.txt</code> file has been removed.\n"
                "The bot is now operating in 5-engine cookie-less YouTube bypass mode.",
                parse_mode=ParseMode.HTML,
            )
            return

        # Attempt to parse pasted cookie content directly
        raw_msg = update.effective_message.text or ""
        raw_text = raw_msg.split(None, 1)[1] if " " in raw_msg else ""
        if raw_text and config.save_cookies_file(raw_text):
            st = config.get_cookies_status()
            await update.effective_message.reply_text(_format_cookies_updated_msg(st), parse_mode=ParseMode.HTML)
            return

    st = config.get_cookies_status()
    api_st = config.get_api_server_info()
    loaded_icon = "✅ Active" if st.get("loaded") else "⚠️ Inactive / Missing"
    yt_login_icon = "🔑 Authenticated" if st.get("has_login") else "👤 Guest Session"
    ig_login_icon = "🔑 Authenticated" if st.get("has_ig_login") else ("👤 Guest Session" if st.get("instagram_cookies", 0) > 0 else "None")
    tb_login_icon = "🔑 Authenticated" if st.get("has_tb_login") else ("👤 Guest Session" if st.get("terabox_cookies", 0) > 0 else "Bypass")
    api_engine_icon = "🚀 Local Bot API Server" if api_st.get("is_local") else "☁️ Cloud Bot API (Default)"

    msg = (
        "🍪 <b>Platform & API Server Diagnostics</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🌐 <b>Telegram Engine:</b> {api_engine_icon}\n"
        f"• <b>Max Upload Limit:</b> <code>{api_st.get('max_filesize_mb', 50):.0f} MB</code>\n"
        f"• <b>Server Base URL:</b> <code>{html.escape(api_st.get('base_url', ''))}</code>\n"
        f"• <b>Auto-Split Large Videos:</b> <code>{'Enabled' if api_st.get('auto_split') else 'Disabled'}</code>\n\n"
        f"🍪 <b>Cookies Status:</b> {loaded_icon}\n"
        f"• <b>Details:</b> {html.escape(st.get('message', ''))}\n"
        f"• <b>Total Cookies:</b> <code>{st.get('total_cookies', 0)}</code>\n"
        f"• <b>YouTube:</b> <code>{st.get('youtube_cookies', 0)}</code> cookies ({yt_login_icon})\n"
        f"• <b>Instagram:</b> <code>{st.get('instagram_cookies', 0)}</code> cookies ({ig_login_icon})\n"
        f"• <b>TeraBox:</b> <code>{st.get('terabox_cookies', 0)}</code> cookies ({tb_login_icon})\n"
        f"• <b>Storage File:</b> <code>{html.escape(str(st.get('path') or 'None'))}</code>\n\n"
        "⚡ <b>Cookie-Less Bypass:</b> YouTube runs <code>BotGuard POT + pytubefix + Cobalt + Piped + Invidious</code> automatically.\n\n"
        "📤 <b>How to Manage Cookies:</b>\n"
        "1. Send or forward a <code>cookies.txt</code> or <code>cookies.json</code> file to this chat.\n"
        "2. Or paste cookies via <code>/cookies &lt;content&gt;</code>.\n"
        "3. Clear cookies anytime with <code>/cookies clear</code>."
    )
    await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)


async def admin_document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Allow admin to send cookies.txt or cookies.json directly to the bot to update authentication."""
    message = update.message
    if not message or not message.document:
        return

    user = update.effective_user
    if not config.is_admin(user):
        return

    doc = message.document
    filename = (doc.file_name or "").lower()

    if not (filename.endswith((".txt", ".json", ".tsv")) or "cookie" in filename):
        return

    status_msg = await message.reply_text("⏳ <i>Processing cookies document...</i>", parse_mode=ParseMode.HTML)

    try:
        file = await doc.get_file()
        file_bytes = await file.download_as_bytearray()
        content = file_bytes.decode("utf-8", errors="ignore")

        success = config.save_cookies_file(content)
        if success:
            st = config.get_cookies_status()
            await status_msg.edit_text(_format_cookies_updated_msg(st), parse_mode=ParseMode.HTML)
        else:
            await status_msg.edit_text(
                "❌ <b>Invalid Cookie Content:</b> Could not parse any valid cookie entries from file. "
                "Supported formats: Netscape tab-separated text or JSON (EditThisCookie/Cookie-Editor).",
                parse_mode=ParseMode.HTML,
            )
    except Exception as e:
        logger.exception("Error updating cookies from document")
        await status_msg.edit_text(
            f"❌ <b>Error processing cookies:</b> {html.escape(str(e))}",
            parse_mode=ParseMode.HTML,
        )


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log any unhandled exceptions during update processing."""
    logger.error("Exception while handling an update: %s", context.error, exc_info=context.error)


async def post_init(application: Application) -> None:
    """Register bot commands in Telegram's native command menu (user + admin scopes)."""
    user_commands = [
        BotCommand("start", "Start the bot & main menu"),
        BotCommand("dl", "Download link (optional quality: /dl 720 url)"),
        BotCommand("mp3", "Extract MP3 audio (192kbps)"),
        BotCommand("pfp", "Download HD profile picture / avatar"),
        BotCommand("stop", "Stop active downloads & clear sessions"),
        BotCommand("channels", "Explore Mod APK & 4K Wallpaper channels"),
        BotCommand("ping", "Check bot latency & server status"),
        BotCommand("server", "Check API limits & engine mode"),
        BotCommand("stats", "View download analytics"),
        BotCommand("help", "User manual & instructions"),
        BotCommand("about", "About bot & specifications"),
        BotCommand("admin", "Contact developer / support"),
    ]
    admin_commands = user_commands + [
        BotCommand("cookies", "Cookie diagnostics & upload"),
        BotCommand("clean", "Purge leftover temp downloads"),
        BotCommand("changelog", "View latest release notes"),
        BotCommand("broadcast", "Broadcast message to all users"),
    ]
    try:
        await application.bot.set_my_commands(user_commands)
        for adm_id in getattr(config, "ADMIN_USER_IDS", set()):
            try:
                await application.bot.set_my_commands(admin_commands, scope=BotCommandScopeChat(chat_id=adm_id))
            except Exception:
                pass
        logger.info("Telegram command menu successfully registered.")
    except Exception as e:
        logger.warning("Could not register Telegram command menu: %s", e)


class HealthHandler(BaseHTTPRequestHandler):
    """Simple HTTP handler to satisfy cloud health checks and provide lightweight telemetry."""

    def do_GET(self):
        if self.path.startswith("/health"):
            payload = json.dumps({
                "status": "ok",
                "version": config.BOT_VERSION,
                "uptime": analytics.format_uptime(),
                "active_downloads": get_active_downloads_count(),
                "max_concurrent": MAX_CONCURRENT_DOWNLOADS,
                "max_upload_mb": config.get_max_upload_mb(),
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(payload)
            return

        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(f"OK - Universal Media Downloader Bot v{config.BOT_VERSION} running\n".encode("utf-8"))

    def log_message(self, format, *args):
        # Suppress periodic health check logs to keep terminal output clean
        pass


def start_health_server():
    """Start lightweight HTTP server in a daemon thread for cloud hosting (e.g. Render)."""
    port = int(os.environ.get("PORT", "8080"))
    try:
        server = HTTPServer(("0.0.0.0", port), HealthHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        logger.info("Health check server active on port %d", port)
    except Exception as e:
        logger.warning("Could not start health check server on port %d: %s", port, e)


def main():
    """Start the Telegram Downloader Bot."""
    if not config.TELEGRAM_BOT_TOKEN or config.TELEGRAM_BOT_TOKEN == "your_telegram_bot_token_here":
        print("\n" + "=" * 60)
        print("❌ Error: TELEGRAM_BOT_TOKEN is not configured in .env!")
        print("=" * 60)
        print("To run the bot:")
        print("1. Open Telegram and message @BotFather")
        print("2. Send /newbot to create a new bot and copy the API Token")
        print("3. Open .env in your project and replace:")
        print("   TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here")
        print("   with your actual bot token, e.g.:")
        print("   TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrSTUvwxYZ")
        print("4. Restart the bot: python3 bot.py")
        print("=" * 60 + "\n")
        return

    # Clean up stale temporary download directories left by prior runs
    cleaned_dirs = downloader.cleanup_stale_dirs(max_age_seconds=7200)
    if cleaned_dirs:
        logger.info("Cleaned up %d stale temporary download folder(s).", cleaned_dirs)

    # Start health check server for cloud hosting platforms (Render, Koyeb, etc.)
    start_health_server()

    # Auto-start or connect to Local Telegram Bot API server (unlocks 2,000 MB / 2 GB native uploads)
    import local_api_manager
    if getattr(config, "AUTO_START_LOCAL_BOT_API", True) and config.TELEGRAM_API_ID and config.TELEGRAM_API_HASH:
        if not local_api_manager.is_server_listening(port=8081):
            if local_api_manager.start_local_bot_api(config.TELEGRAM_API_ID, config.TELEGRAM_API_HASH, port=8081):
                atexit.register(local_api_manager.stop_local_bot_api)
                config.LOCAL_BOT_API_URL = "http://127.0.0.1:8081"
                config.LOCAL_BOT_API_LOCAL_MODE = True
                config.MAX_FILE_SIZE_MB = 2000.0
        elif not config.LOCAL_BOT_API_URL:
            config.LOCAL_BOT_API_URL = "http://127.0.0.1:8081"
            config.LOCAL_BOT_API_LOCAL_MODE = True
            config.MAX_FILE_SIZE_MB = 2000.0

    print("🚀 Initializing Universal Media Downloader Bot...")
    builder = (
        Application.builder()
        .token(config.TELEGRAM_BOT_TOKEN)
        .concurrent_updates(True)
        .read_timeout(1800)
        .write_timeout(1800)
        .connect_timeout(60)
        .pool_timeout(60)
        .post_init(post_init)
    )

    if config.LOCAL_BOT_API_URL:
        # Verify local server is reachable before binding
        local_healthy = False
        parsed_u = urlparse(config.LOCAL_BOT_API_URL)
        host = parsed_u.hostname or "localhost"
        port = parsed_u.port or 8081
        try:
            with socket.create_connection((host, port), timeout=1.5):
                local_healthy = True
        except Exception:
            local_healthy = False

        if local_healthy:
            base_url = config.LOCAL_BOT_API_URL.rstrip("/")
            if not base_url.endswith("/bot"):
                bot_base = f"{base_url}/bot"
                file_base = f"{base_url}/file/bot"
            else:
                bot_base = base_url
                file_base = base_url.replace("/bot", "/file/bot")
            builder = builder.base_url(bot_base).base_file_url(file_base)
            if config.LOCAL_BOT_API_LOCAL_MODE:
                builder = builder.local_mode(True)
            print(f"🌐 Local Bot API Server active: {bot_base} (Max file size: {config.MAX_FILE_SIZE_MB:.0f} MB, local_mode={config.LOCAL_BOT_API_LOCAL_MODE})")
        else:
            print(f"⚠️ Warning: LOCAL_BOT_API_URL ({config.LOCAL_BOT_API_URL}) is not running on {host}:{port}.")
            print(f"☁️ Automatically falling back to Cloud Telegram API (Standard 50 MB upload limit).")
            config.LOCAL_BOT_API_URL = ""
            config.LOCAL_BOT_API_LOCAL_MODE = False
            config.MAX_FILE_SIZE_MB = 50.0
    else:
        print(f"☁️ Cloud Telegram API active (Standard {config.MAX_FILE_SIZE_MB:.0f} MB upload limit).")

    app = builder.build()

    # Core commands
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("dl", download_command))
    app.add_handler(CommandHandler("download", download_command))
    app.add_handler(CommandHandler("channels", channels_command))
    app.add_handler(CommandHandler("explore", channels_command))
    app.add_handler(CommandHandler("server", server_status_command))
    app.add_handler(CommandHandler("api", server_status_command))
    app.add_handler(CommandHandler("admin", admin_command))
    app.add_handler(CommandHandler("contact", admin_command))
    app.add_handler(CommandHandler("about", about_command))
    app.add_handler(CommandHandler("changelog", changelog_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("analytics", stats_command))
    app.add_handler(CommandHandler("stop", stop_command))
    app.add_handler(CommandHandler("cancel", stop_command))
    app.add_handler(CommandHandler("ping", ping_command))
    app.add_handler(CommandHandler("clean", clean_command))
    app.add_handler(CommandHandler("clearcache", clean_command))
    app.add_handler(CommandHandler("broadcast", broadcast_command))
    app.add_handler(CommandHandler("cookies", cookies_command))
    app.add_handler(CommandHandler("cookie", cookies_command))
    app.add_handler(CommandHandler("mp3", audio_command))
    app.add_handler(CommandHandler("audio", audio_command))
    app.add_handler(CommandHandler("pfp", profile_command))
    app.add_handler(CommandHandler("profile", profile_command))
    app.add_handler(CommandHandler("avatar", profile_command))

    # Buttons callback
    app.add_handler(CallbackQueryHandler(button_callback_handler))

    # All text & captioned messages with URLs or handles
    app.add_handler(MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, text_handler))

    # Admin document handler in separate group (handles cookies.txt/json without blocking captioned media URLs)
    app.add_handler(MessageHandler(filters.Document.ALL & ~filters.COMMAND, admin_document_handler), group=1)

    # Global unhandled error handler
    app.add_error_handler(global_error_handler)

    print(f"✅ Bot is running! Admin: {config.ADMIN_USERNAME}")
    print("🤖 Polling Telegram updates...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

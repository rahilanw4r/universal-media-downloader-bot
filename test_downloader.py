import unittest
import tempfile
from unittest import mock
from unittest.mock import patch, MagicMock
from pathlib import Path
from downloader import (
    find_urls,
    detect_platform,
    detect_link_type,
    is_pinterest_url,
    resolve_pinterest_url,
    is_twitter_url,
    is_instagram_url,
    extract_instagram_shortcode,
    is_tiktok_url,
    is_youtube_url,
    normalize_youtube_url,
    extract_youtube_video_id,
    is_terabox_url,
    extract_terabox_surl,
    is_diskwala_url,
    extract_diskwala_id,
    is_reddit_url,
    resolve_reddit_url,
    extract_v_reddit_id,
    extract_reddit_video_id,
    is_github_url,
    is_profile_url,
    parse_profile_input,
    enhance_profile_avatar,
    render_progress_bar,
    MediaDownloader,
    FFMPEG_EXE,
    DownloaderError,
    VIDEO_EXTS,
    IMAGE_EXTS,
)
import config
import analytics


class DummyTelegramUser:
    def __init__(self, id: int, username: str = "", first_name: str = ""):
        self.id = id
        self.username = username
        self.first_name = first_name


class TestDownloader(unittest.TestCase):

    def test_find_urls(self):
        text = "Check out this reel https://www.instagram.com/reel/C3abc123/ and this yt https://youtu.be/dQw4w9WgXcQ"
        urls = find_urls(text)
        self.assertEqual(len(urls), 2)
        self.assertIn("https://www.instagram.com/reel/C3abc123/", urls)
        self.assertIn("https://youtu.be/dQw4w9WgXcQ", urls)

    def test_detect_platform(self):
        self.assertEqual(detect_platform("https://www.instagram.com/reel/abc123/"), "Instagram")
        self.assertEqual(detect_platform("https://www.instagram.com/p/abc123/"), "Instagram")
        self.assertEqual(detect_platform("https://youtu.be/abc123"), "YouTube")
        self.assertEqual(detect_platform("https://x.com/user/status/123"), "X (Twitter)")
        self.assertEqual(detect_platform("https://twitter.com/user/status/123"), "X (Twitter)")
        self.assertEqual(detect_platform("https://www.tiktok.com/@user/video/123"), "TikTok")
        self.assertEqual(detect_platform("https://terabox.com/s/1abc123"), "TeraBox")
        self.assertEqual(detect_platform("https://teraboxapp.com/s/1abc123"), "TeraBox")
        self.assertEqual(detect_platform("https://1024tera.com/s/1xyz987"), "TeraBox")
        self.assertEqual(detect_platform("https://diskwala.com/app/66fd54e2"), "DiskWala")
        self.assertEqual(detect_platform("https://diskwala.fun/s/12345"), "DiskWala")
        self.assertEqual(detect_platform("https://pin.it/abc123"), "Pinterest")
        self.assertEqual(detect_platform("https://www.reddit.com/r/videos/comments/123/"), "Reddit")
        self.assertEqual(detect_platform("https://example.com/video.mp4"), "Web Video")
        self.assertEqual(detect_platform("https://www.bbc.com/news/world-12345"), "BBC News")
        self.assertEqual(detect_platform("https://techcrunch.com/2024/01/01/startup/"), "TechCrunch")
        self.assertEqual(detect_platform("https://example.com/photo.jpg"), "Image File")

    def test_detect_link_type(self):
        # Images
        self.assertEqual(detect_link_type("https://example.com/photo.jpg"), "image")
        self.assertEqual(detect_link_type("https://i.redd.it/abc.png?width=100"), "image")
        self.assertEqual(detect_link_type("https://i.imgur.com/xyz.webp"), "image")
        # Videos
        self.assertEqual(detect_link_type("https://example.com/movie.mp4"), "video")
        self.assertEqual(detect_link_type("https://youtu.be/dQw4w9WgXcQ"), "video")
        self.assertEqual(detect_link_type("https://www.tiktok.com/@user/video/123"), "video")
        self.assertEqual(detect_link_type("https://v.redd.it/zv89llsvexdz"), "video")
        self.assertEqual(detect_link_type("https://www.instagram.com/reel/C-5oIqKx0Xh/"), "video")
        self.assertEqual(detect_link_type("https://www.reddit.com/video/zv89llsvexdz"), "video")
        # Documents
        self.assertEqual(detect_link_type("https://github.com/user/repo"), "document")
        self.assertEqual(detect_link_type("https://example.com/files/archive.zip"), "document")
        self.assertEqual(detect_link_type("https://example.com/manual.pdf"), "document")
        # Audio
        self.assertEqual(detect_link_type("https://example.com/song.mp3"), "audio")
        self.assertEqual(detect_link_type("https://soundcloud.com/artist/track"), "audio")
        # Articles & News
        self.assertEqual(detect_link_type("https://www.bbc.com/news/technology-123"), "article")
        self.assertEqual(detect_link_type("https://techcrunch.com/article/ai-breakthrough/"), "article")
        self.assertEqual(detect_link_type("https://medium.com/@author/my-story"), "article")
        # Social
        self.assertEqual(detect_link_type("https://instagram.com/p/abc123/"), "social")
        self.assertEqual(detect_link_type("https://twitter.com/user/status/123"), "social")
        self.assertEqual(detect_link_type("https://www.reddit.com/r/funny/comments/123/title/"), "social")

    def test_platform_helpers(self):
        self.assertTrue(is_pinterest_url("https://www.pinterest.com/pin/123456/"))
        self.assertTrue(is_pinterest_url("https://pin.it/abc1234"))
        self.assertFalse(is_pinterest_url("https://youtube.com/watch?v=123"))
        self.assertEqual(
            resolve_pinterest_url("https://www.pinterest.com/pin/123456/"),
            "https://www.pinterest.com/pin/123456/",
        )

        self.assertTrue(is_twitter_url("https://x.com/NASA/status/1783547844005695627"))
        self.assertTrue(is_twitter_url("https://twitter.com/user/status/123"))
        self.assertFalse(is_twitter_url("https://instagram.com/p/123"))
        self.assertFalse(is_twitter_url("https://terabox.com/s/123456"))
        self.assertFalse(is_twitter_url("https://diskwala.com/app/123456"))

        self.assertTrue(is_instagram_url("https://www.instagram.com/p/C-123456/"))
        self.assertTrue(is_instagram_url("https://instagram.com/reel/C-123456/"))
        self.assertTrue(is_instagram_url("https://instagr.am/p/C-123456/"))
        self.assertFalse(is_instagram_url("https://x.com/user/status/123"))

        self.assertTrue(is_tiktok_url("https://www.tiktok.com/@user/video/123456"))
        self.assertTrue(is_tiktok_url("https://vm.tiktok.com/ZM12345/"))
        self.assertTrue(is_tiktok_url("https://vt.tiktok.com/ZS12345/"))
        self.assertFalse(is_tiktok_url("https://youtube.com/watch?v=123"))

    def test_extract_instagram_shortcode(self):
        self.assertEqual(extract_instagram_shortcode("https://www.instagram.com/p/C-5oIqKx0Xh/"), "C-5oIqKx0Xh")
        self.assertEqual(extract_instagram_shortcode("https://www.instagram.com/p/C-5oIqKx0Xh?igsh=MWQ1ZGUxMzBkMA=="), "C-5oIqKx0Xh")
        self.assertEqual(extract_instagram_shortcode("https://www.instagram.com/reel/C-5oIqKx0Xh/?utm_source=ig_web"), "C-5oIqKx0Xh")
        self.assertEqual(extract_instagram_shortcode("https://www.instagram.com/reels/C-5oIqKx0Xh"), "C-5oIqKx0Xh")
        self.assertEqual(extract_instagram_shortcode("https://www.instagram.com/share/p/C-5oIqKx0Xh/?igsh=123"), "C-5oIqKx0Xh")
        self.assertEqual(extract_instagram_shortcode("https://www.instagram.com/share/reel/C-5oIqKx0Xh/"), "C-5oIqKx0Xh")
        self.assertEqual(extract_instagram_shortcode("https://www.instagram.com/tv/C-5oIqKx0Xh/"), "C-5oIqKx0Xh")
        self.assertEqual(extract_instagram_shortcode("https://www.instagram.com/username/p/C-5oIqKx0Xh/"), "C-5oIqKx0Xh")
        self.assertEqual(extract_instagram_shortcode("https://instagr.am/p/C-5oIqKx0Xh/"), "C-5oIqKx0Xh")
        self.assertIsNone(extract_instagram_shortcode("https://youtube.com/watch?v=123"))

    def test_diskwala_helpers(self):
        self.assertTrue(is_diskwala_url("https://diskwala.com/app/66fd54e2abc"))
        self.assertTrue(is_diskwala_url("https://www.diskwala.com/app/66fd54e2abc"))
        self.assertTrue(is_diskwala_url("https://diskwala.fun/s/123456"))
        self.assertTrue(is_diskwala_url("https://diskwala.com/c/mycode"))
        self.assertFalse(is_diskwala_url("https://youtube.com/watch?v=123"))
        self.assertFalse(is_diskwala_url("https://terabox.com/s/123"))

        self.assertEqual(extract_diskwala_id("https://diskwala.com/app/66fd54e2abc"), "66fd54e2abc")
        self.assertEqual(extract_diskwala_id("https://diskwala.fun/s/myfile123"), "myfile123")
        self.assertEqual(extract_diskwala_id("https://diskwala.com/c/sharecode"), "sharecode")
        self.assertEqual(extract_diskwala_id("https://diskwala.com/file?id=target_id"), "target_id")

    def test_terabox_helpers(self):
        self.assertTrue(is_terabox_url("https://teraboxapp.com/s/1RCBLl4RBXh446ZKoHgHZJt_Q"))
        self.assertTrue(is_terabox_url("https://www.1024tera.com/sharing/link?surl=RCBLl4RBXh446ZKoHgHZJt_Q"))
        self.assertTrue(is_terabox_url("https://terabox.com/s/1abcdef"))
        self.assertFalse(is_terabox_url("https://youtube.com/watch?v=123"))

        self.assertEqual(extract_terabox_surl("https://teraboxapp.com/s/1RCBLl4RBXh446ZKoHgHZJt_Q"), "RCBLl4RBXh446ZKoHgHZJt_Q")
        self.assertEqual(extract_terabox_surl("https://1024tera.com/sharing/link?surl=TEST_KEY_123"), "TEST_KEY_123")

    def test_media_extensions(self):
        self.assertIn(".mp4", VIDEO_EXTS)
        self.assertIn(".png", IMAGE_EXTS)
        self.assertIn(".jpg", IMAGE_EXTS)
        self.assertIn(".webp", IMAGE_EXTS)

    def test_render_progress_bar(self):
        bar_0 = render_progress_bar(0, width=10)
        self.assertEqual(bar_0, "[░░░░░░░░░░] 0%")

        bar_50 = render_progress_bar(50, width=10)
        self.assertEqual(bar_50, "[█████░░░░░] 50%")

        bar_100 = render_progress_bar(100, width=10)
        self.assertEqual(bar_100, "[██████████] 100%")

    def test_user_auth(self):
        # By default when whitelist is empty, any user is allowed
        self.assertTrue(config.is_user_allowed(12345678))

    def test_ffmpeg_resolved(self):
        self.assertTrue(bool(FFMPEG_EXE), "FFmpeg binary should be resolved")

    def test_admin_config(self):
        self.assertEqual(config.ADMIN_USERNAME, "@RahilAnw4r")
        self.assertIn("RahilAnw4r", config.ADMIN_LINK)

    def test_admin_check(self):
        admin_user = DummyTelegramUser(id=12345, username="RahilAnw4r")
        self.assertTrue(config.is_admin(admin_user))

        normal_user = DummyTelegramUser(id=67890, username="regular_joe")
        self.assertFalse(config.is_admin(normal_user))

        # Whitelisted users should NOT have admin privileges
        orig_whitelist = list(config.ALLOWED_TELEGRAM_USER_IDS)
        try:
            config.ALLOWED_TELEGRAM_USER_IDS = [67890]
            self.assertFalse(config.is_admin(normal_user))
        finally:
            config.ALLOWED_TELEGRAM_USER_IDS = orig_whitelist

    def test_analytics(self):
        with tempfile.TemporaryDirectory() as td:
            orig_db = analytics.DB_PATH
            try:
                analytics.DB_PATH = Path(td) / "test_bot.db"
                analytics._init_db()

                test_uid = 777888999
                analytics.track_user(test_uid, "tester_bot", "Tester")
                self.assertIn(test_uid, analytics.get_all_user_ids())

                analytics.track_download(test_uid, "YouTube", "video")
                analytics.track_download(test_uid, "Instagram", "photo")

                summary = analytics.get_analytics_summary()
                self.assertEqual(summary["total_users"], 1)
                self.assertEqual(summary["total_downloads"], 2)

                # Check admin dashboard generator returns non-empty formatted stats
                admin_dash = analytics.format_admin_dashboard()
                self.assertIn("Bot Analytics", admin_dash)
                self.assertIn("YouTube", admin_dash)

                uptime_str = analytics.format_uptime()
                self.assertTrue(bool(uptime_str))
                self.assertTrue(any(unit in uptime_str for unit in ("s", "m", "h", "d")))
            finally:
                analytics.DB_PATH = orig_db

    def test_cookies_management(self):
        # Test cleaning raw cookie content
        raw_cookie = ".youtube.com\tTRUE\t/\tTRUE\t1799999999\tLOGIN_INFO\tabc123"
        cleaned = config._clean_cookie_content(raw_cookie)
        self.assertTrue(cleaned.startswith("# Netscape HTTP Cookie File"))
        self.assertIn("LOGIN_INFO", cleaned)

        # Test base64 cookie normalization
        import base64
        b64 = base64.b64encode(raw_cookie.encode("utf-8")).decode("utf-8")
        cleaned_b64 = config._clean_cookie_content(b64)
        self.assertIn("LOGIN_INFO", cleaned_b64)

        # Test JSON cookie normalization (EditThisCookie format)
        import json
        json_cookies = json.dumps([
            {"domain": ".youtube.com", "name": "LOGIN_INFO", "value": "json_token", "path": "/", "secure": True},
            {"domain": ".instagram.com", "name": "sessionid", "value": "ig_sess", "path": "/", "secure": True},
        ])
        cleaned_json = config._clean_cookie_content(json_cookies)
        self.assertTrue(cleaned_json.startswith("# Netscape HTTP Cookie File"))
        self.assertIn("json_token", cleaned_json)
        self.assertIn("ig_sess", cleaned_json)

        # Test space-to-tab normalization
        space_cookie = ".youtube.com   TRUE   /   TRUE   1799999999   LOGIN_INFO   space123"
        cleaned_space = config._clean_cookie_content(space_cookie)
        self.assertIn("\tLOGIN_INFO\tspace123", cleaned_space)

        # Test raw header format normalization (key=val; key2=val2)
        header_cookie = "LOGIN_INFO=hdr123; sessionid=ig456; ndus=tb789"
        cleaned_header = config._clean_cookie_content(header_cookie)
        self.assertIn("hdr123", cleaned_header)
        self.assertIn("ig456", cleaned_header)
        self.assertIn("tb789", cleaned_header)

        # Test cookie file validation helper
        d = MediaDownloader()
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            valid_file = Path(td) / "valid.txt"
            valid_file.write_text(cleaned)
            self.assertTrue(d._is_valid_cookie_file(valid_file))

            bad_file = Path(td) / "bad.txt"
            bad_file.write_text("random junk that is not cookies")
            self.assertFalse(d._is_valid_cookie_file(bad_file))

        # Test cookie status diagnostics
        status = config.get_cookies_status()
        self.assertIn("loaded", status)
        self.assertIn("youtube_cookies", status)
        self.assertIn("instagram_cookies", status)
        self.assertIn("terabox_cookies", status)

    def test_force_sub_channel_config(self):
        self.assertTrue(hasattr(config, "FORCE_SUB_CHANNEL"))
        self.assertEqual(config.FORCE_SUB_CHANNEL, "@BootScreenCommunity")
        self.assertEqual(config.FORCE_SUB_LABEL, "Community")
        self.assertEqual(config.get_force_sub_chat_id(), "@BootScreenCommunity")
        self.assertEqual(config.get_force_sub_url(), "https://t.me/BootScreenCommunity")

    def test_community_force_sub_gate_and_verification(self):
        try:
            import asyncio
            from unittest.mock import AsyncMock
            import bot
        except ModuleNotFoundError as e:
            if "telegram" in str(e):
                self.skipTest("python-telegram-bot not installed in test environment")
            raise

        with patch.object(config, "ADMIN_USER_IDS", {999999}), \
             patch.object(config, "FORCE_SUB_CHANNEL", "@BootScreenCommunity"), \
             patch.object(config, "FORCE_SUB_LABEL", "Community"):
            regular_user = DummyTelegramUser(4242, "newuser", "Alex")
            upd = MagicMock()
            upd.effective_user = regular_user
            upd.effective_chat = MagicMock(type="private", id=4242)
            upd.message = MagicMock()
            upd.message.reply_text = AsyncMock()
            upd.callback_query = None

            ctx = MagicMock()
            ctx.bot = MagicMock()
            ctx.bot.username = "testbot"
            ctx.bot.get_chat_member = AsyncMock(return_value=MagicMock(status="left", is_member=False))

            # Non-member must be blocked and see Community button linking to BootScreenCommunity without BootScreen text
            allowed = asyncio.run(bot.require_channel_membership(upd, ctx))
            self.assertFalse(allowed)
            upd.message.reply_text.assert_called_once()
            gate_text = upd.message.reply_text.call_args[0][0]
            gate_kb = upd.message.reply_text.call_args[1]["reply_markup"]
            self.assertIn("Community", gate_text)
            self.assertNotIn("bootscreen", gate_text.lower())
            btn_urls = [b.url for row in gate_kb.inline_keyboard for b in row if b.url]
            btn_texts = [b.text for row in gate_kb.inline_keyboard for b in row]
            self.assertIn("https://t.me/BootScreenCommunity", btn_urls)
            self.assertTrue(any("Community" in t and "bootscreen" not in t.lower() for t in btn_texts))

            # Callback still fails while status="left", then unlocks in-place when status="member"
            cb_upd = MagicMock()
            cb_upd.effective_user = regular_user
            cb_upd.effective_chat = MagicMock(type="private", id=4242)
            cb_upd.effective_message = MagicMock()
            cb_upd.effective_message.reply_text = AsyncMock()
            cb_upd.callback_query = MagicMock()
            cb_upd.callback_query.data = "check_membership"
            cb_upd.callback_query.answer = AsyncMock()
            cb_upd.callback_query.message = MagicMock()
            cb_upd.callback_query.message.edit_text = AsyncMock()

            asyncio.run(bot.button_callback_handler(cb_upd, ctx))
            cb_upd.callback_query.answer.assert_called_once()
            self.assertIn("Community", cb_upd.callback_query.answer.call_args[0][0])
            cb_upd.callback_query.message.edit_text.assert_not_called()

            # Simulate user joined -> gate transforms seamlessly into /start menu
            ctx.bot.get_chat_member = AsyncMock(return_value=MagicMock(status="member", is_member=True))
            cb_upd.callback_query.answer.reset_mock()
            asyncio.run(bot.button_callback_handler(cb_upd, ctx))
            self.assertIn("Verified", cb_upd.callback_query.answer.call_args[0][0])
            cb_upd.callback_query.message.edit_text.assert_called_once()
            self.assertIn("Send any link", cb_upd.callback_query.message.edit_text.call_args[0][0])

    def test_bot_command_handlers(self):
        try:
            import bot
            self.assertTrue(callable(bot.ping_command))
            self.assertTrue(callable(bot.clean_command))
            self.assertTrue(callable(bot.stop_command))
            self.assertTrue(callable(bot.download_command))
            self.assertTrue(callable(bot.server_status_command))
            self.assertTrue(callable(bot.post_init))

            # Verify helper views & reply/arg extraction
            dummy_user = DummyTelegramUser(12345, "tester", "Tom & <Jerry>")
            start_txt, start_kb = bot._build_start_view(dummy_user, "my_test_bot")
            self.assertIn("Tom &amp; &lt;Jerry&gt;", start_txt)
            self.assertNotIn("GitHub", start_txt)
            self.assertIn("TeraBox", start_txt)
            self.assertIn("DiskWala", start_txt)
            self.assertIn("/dl", start_txt)
            self.assertTrue(len(start_kb.inline_keyboard) >= 2)

            help_txt, help_kb = bot._build_help_view(dummy_user)
            self.assertIn("/dl", help_txt)
            self.assertIn("50-item", help_txt)
            self.assertTrue(len(help_kb.inline_keyboard) >= 1)

            fake_ctx = MagicMock()
            fake_ctx.args = []
            fake_upd = MagicMock()
            fake_upd.effective_message.reply_to_message.text = None
            fake_upd.effective_message.reply_to_message.caption = "Check this: https://youtu.be/dQw4w9WgXcQ"
            self.assertEqual(bot._extract_reply_or_arg_text(fake_upd, fake_ctx), "Check this: https://youtu.be/dQw4w9WgXcQ")

            # Verify /pfp empty usage lists all 9 supported sites
            import asyncio
            from unittest.mock import AsyncMock
            pfp_upd = MagicMock()
            pfp_upd.effective_user = dummy_user
            pfp_upd.effective_message = MagicMock()
            pfp_upd.effective_message.reply_to_message = None
            pfp_upd.effective_message.reply_text = AsyncMock()
            with patch("bot.check_user_auth", new=AsyncMock(return_value=True)):
                asyncio.run(bot.profile_command(pfp_upd, fake_ctx))
            pfp_help_txt = pfp_upd.effective_message.reply_text.call_args[0][0]
            for site_name in ("Instagram", "YouTube", "TikTok", "Twitter", "Threads", "Reddit", "Pinterest", "GitHub", "Telegram"):
                self.assertIn(site_name, pfp_help_txt)
        except ModuleNotFoundError as e:
            if "telegram" in str(e):
                self.skipTest("python-telegram-bot not installed in test environment")
            raise

    def test_sanitize_image_file(self):
        from downloader import sanitize_image_file
        import tempfile
        from PIL import Image

        with tempfile.TemporaryDirectory() as td:
            # Create a simple valid image
            img_path = Path(td) / "test.png"
            img = Image.new("RGB", (100, 100), color="blue")
            img.save(img_path, format="PNG")

            sanitized = sanitize_image_file(img_path)
            self.assertIsNotNone(sanitized)
            self.assertTrue(sanitized.exists())
            self.assertEqual(sanitized.suffix.lower(), ".jpg")

    def test_instagram_oembed_parsing(self):
        from unittest.mock import patch, MagicMock
        import tempfile
        from downloader import MediaDownloader
        from PIL import Image

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            # Create a mock valid image payload
            sample_img = temp_path / "sample.jpg"
            Image.new("RGB", (50, 50), color="green").save(sample_img, format="JPEG")
            img_bytes = sample_img.read_bytes()

            mock_oembed_resp = MagicMock()
            mock_oembed_resp.status_code = 200
            mock_oembed_resp.json.return_value = {
                "title": "Beautiful Sunset in Hawaii",
                "author_name": "traveler_jane",
                "thumbnail_url": "https://instagram.example.com/sunset.jpg",
            }

            mock_img_resp = MagicMock()
            mock_img_resp.status_code = 200
            mock_img_resp.content = img_bytes

            def mock_requests_get(url, *args, **kwargs):
                if "oembed" in url:
                    return mock_oembed_resp
                return mock_img_resp

            with patch("downloader.instaloader", None):
                with patch("downloader.requests.get", side_effect=mock_requests_get):
                    with patch.object(d, "_download_instagram_saveinsta", return_value=None):
                        with patch.object(d, "_download_instagram_cobalt", return_value=None):
                            with patch.object(d, "_download_gallery_dl", return_value=None):
                                with patch("downloader.yt_dlp.YoutubeDL", side_effect=Exception("mocked skip")):
                                    res = d._download_instagram("https://www.instagram.com/p/TEST12345/", temp_path)
                                    self.assertIsNotNone(res)
                                    self.assertEqual(res["type"], "photo")
                                    self.assertEqual(res["title"], "Beautiful Sunset in Hawaii")
                                    self.assertEqual(res["uploader"], "traveler_jane")
                                    self.assertEqual(len(res["file_paths"]), 1)
                                    self.assertTrue(res["file_path"].exists())

    def test_api_server_info(self):
        info = config.get_api_server_info()
        self.assertIn("version", info)
        self.assertEqual(info["version"], config.BOT_VERSION)
        self.assertIn("is_local", info)
        self.assertIn("base_url", info)
        self.assertIn("max_filesize_mb", info)
        self.assertIn("auto_split", info)
        self.assertIn("compression_enabled", info)
        self.assertFalse(info["compression_enabled"])
        self.assertGreaterEqual(info["max_filesize_mb"], 50.0)

    def test_split_video_under_threshold(self):
        from downloader import MediaDownloader
        import tempfile
        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tiny.mp4"
            p.write_bytes(b"dummy video content")
            parts = d._split_video_into_parts(p, Path(td), target_part_size_mb=50.0)
            self.assertEqual(parts, [p])

    def test_keyboard_and_duration_helpers(self):
        try:
            import bot
            # Verify duration formatter
            self.assertEqual(bot.format_duration(65), "01:05")
            self.assertEqual(bot.format_duration(3665), "1:01:05")
            self.assertEqual(bot.format_duration(0), "")

            with patch.object(config, "PROMO_CHANNELS_ENABLED", True), \
                 patch.object(config, "MOD_APK_URL", "https://t.me/ModRepository"), \
                 patch.object(config, "MOD_APK_CHANNEL", "ModRepository"), \
                 patch.object(config, "WALLPAPER_URL", "https://t.me/WallpapersRepository"), \
                 patch.object(config, "WALLPAPER_CHANNEL", "WallpapersRepository"):
                kb = bot.get_media_post_keyboard(vid_session_id="test1234")
                self.assertIsNotNone(kb)
                self.assertEqual(len(kb.inline_keyboard), 2)
                self.assertEqual(kb.inline_keyboard[0][0].callback_data, "dl:aud:test1234")
                self.assertEqual(kb.inline_keyboard[1][0].url, "https://t.me/ModRepository")
                self.assertEqual(kb.inline_keyboard[1][1].url, "https://t.me/WallpapersRepository")

                kb_both = bot.get_media_post_keyboard(vid_session_id="v1", doc_session_id="d1")
                self.assertIsNotNone(kb_both)
                self.assertEqual(len(kb_both.inline_keyboard[0]), 2)
                self.assertEqual(kb_both.inline_keyboard[0][1].callback_data, "dl:doc:d1")
                self.assertEqual(len(kb_both.inline_keyboard[1]), 2)

                kb_promo_only = bot.get_media_post_keyboard()
                self.assertIsNotNone(kb_promo_only)
                self.assertEqual(len(kb_promo_only.inline_keyboard), 1)
                self.assertEqual(bot.get_promo_caption_footer(), "")

                # Ensure /start keeps only useful controls (no channel/promo buttons, no Support label, no public Stats)
                with patch.object(config, "ADMIN_USER_IDS", {999999}):
                    _, start_kb = bot._build_start_view(DummyTelegramUser(1, "u", "User"), "mybot")
                    start_urls = [btn.url for row in start_kb.inline_keyboard for btn in row if btn.url]
                    start_labels = [btn.text for row in start_kb.inline_keyboard for btn in row]
                    start_cbs = [btn.callback_data for row in start_kb.inline_keyboard for btn in row if btn.callback_data]
                    self.assertNotIn("https://t.me/ModRepository", start_urls)
                    self.assertNotIn("https://t.me/WallpapersRepository", start_urls)
                    self.assertIn("💬 Contact Dev", start_labels)
                    self.assertIn("https://buymeacoffee.com/rahilanwar", start_urls)
                    self.assertNotIn("💬 Support", start_labels)
                    self.assertNotIn("📊 Stats", start_labels)
                    self.assertNotIn("📊 Admin Stats", start_labels)
                    self.assertNotIn("🚀 Server", start_labels)
                    self.assertNotIn("ℹ️ About", start_labels)
                    self.assertNotIn("open_about", start_cbs)

                    # Even for admins, /start must not include Server, Stats, or About buttons
                    _, adm_start_kb = bot._build_start_view(DummyTelegramUser(999999, "admin", "Admin"), "mybot")
                    adm_start_labels = [btn.text for row in adm_start_kb.inline_keyboard for btn in row]
                    self.assertNotIn("📊 Admin Stats", adm_start_labels)
                    self.assertNotIn("🚀 Server", adm_start_labels)
                    self.assertNotIn("ℹ️ About", adm_start_labels)

                    adm_txt, adm_kb = bot._build_admin_support_view()
                    adm_urls = [btn.url for row in adm_kb.inline_keyboard for btn in row if btn.url]
                    self.assertIn("https://buymeacoffee.com/rahilanwar", adm_txt)
                    self.assertIn("https://buymeacoffee.com/rahilanwar", adm_urls)

                    # Non-admin /stats, /server, and /about must all be blocked cleanly
                    import asyncio
                    from unittest.mock import AsyncMock
                    non_adm_upd = MagicMock()
                    non_adm_upd.effective_user = DummyTelegramUser(1, "u", "User")
                    non_adm_upd.effective_chat = MagicMock(type="private", id=1)
                    non_adm_upd.effective_message = MagicMock()
                    non_adm_upd.effective_message.reply_text = AsyncMock()
                    with patch("bot.check_user_auth", new=AsyncMock(return_value=True)):
                        asyncio.run(bot.stats_command(non_adm_upd, MagicMock()))
                    non_adm_upd.effective_message.reply_text.assert_called_once()
                    denied_msg = non_adm_upd.effective_message.reply_text.call_args[0][0]
                    self.assertIn("Access Denied", denied_msg)

                    non_adm_upd.effective_message.reply_text.reset_mock()
                    with patch("bot.check_user_auth", new=AsyncMock(return_value=True)):
                        asyncio.run(bot.server_status_command(non_adm_upd, MagicMock()))
                    non_adm_upd.effective_message.reply_text.assert_called_once()
                    self.assertIn("Access Denied", non_adm_upd.effective_message.reply_text.call_args[0][0])

                    non_adm_upd.effective_message.reply_text.reset_mock()
                    with patch("bot.check_user_auth", new=AsyncMock(return_value=True)):
                        asyncio.run(bot.about_command(non_adm_upd, MagicMock()))
                    non_adm_upd.effective_message.reply_text.assert_called_once()
                    self.assertIn("Access Denied", non_adm_upd.effective_message.reply_text.call_args[0][0])

                    # Non-admin /ping must only report simple latency without internal telemetry
                    ping_msg = MagicMock()
                    ping_msg.edit_text = AsyncMock()
                    non_adm_upd.effective_message.reply_text = AsyncMock(return_value=ping_msg)
                    with patch("bot.check_user_auth", new=AsyncMock(return_value=True)):
                        asyncio.run(bot.ping_command(non_adm_upd, MagicMock()))
                    ping_text = ping_msg.edit_text.call_args[0][0]
                    self.assertIn("Latency", ping_text)
                    self.assertNotIn("Active Downloads", ping_text)
                    self.assertNotIn("Max Single Upload", ping_text)

                    help_txt_pub, help_kb_pub = bot._build_help_view(DummyTelegramUser(1, "u", "User"))
                    help_cbs = [btn.callback_data for row in help_kb_pub.inline_keyboard for btn in row if btn.callback_data]
                    self.assertNotIn("open_server", help_cbs)
                    self.assertNotIn("open_about", help_cbs)
                    self.assertNotIn("/about", help_txt_pub)

            with patch.object(config, "PROMO_CHANNELS_ENABLED", False):
                self.assertIsNone(bot.get_media_post_keyboard())
                self.assertEqual(bot.get_promo_caption_footer(), "")
        except ModuleNotFoundError as e:
            if "telegram" in str(e):
                self.skipTest("python-telegram-bot not installed in test environment")
            raise

    def test_profile_helpers(self):
        # 1. Profile URL detection
        self.assertTrue(is_profile_url("https://instagram.com/cristiano"))
        self.assertTrue(is_profile_url("https://www.instagram.com/cristiano/"))
        self.assertTrue(is_profile_url("https://instagram.com/cristiano?igsh=123"))
        self.assertFalse(is_profile_url("https://instagram.com/p/C-1234567/"))
        self.assertFalse(is_profile_url("https://instagram.com/reel/C-1234567/"))

        self.assertTrue(is_profile_url("https://x.com/elonmusk"))
        self.assertTrue(is_profile_url("https://twitter.com/elonmusk"))
        self.assertFalse(is_profile_url("https://twitter.com/elonmusk/status/123"))

        self.assertTrue(is_profile_url("https://github.com/torvalds"))
        self.assertFalse(is_profile_url("https://github.com/torvalds/linux"))

        self.assertTrue(is_profile_url("https://t.me/durov"))
        self.assertFalse(is_profile_url("https://t.me/joinchat/123"))

        self.assertTrue(is_profile_url("https://youtube.com/@MrBeast"))
        self.assertFalse(is_profile_url("https://youtube.com/watch?v=123"))

        self.assertTrue(is_profile_url("https://www.tiktok.com/@khaby.lame"))
        self.assertTrue(is_profile_url("https://pinterest.com/pinterest/"))
        self.assertTrue(is_profile_url("https://reddit.com/user/spez"))
        self.assertTrue(is_profile_url("https://threads.net/@zuck"))

        # 2. Input parsing (URL, platform:username, platform username, @handle)
        res_ig = parse_profile_input("https://instagram.com/cristiano")
        self.assertEqual(res_ig, ("Instagram", "cristiano", "https://www.instagram.com/cristiano/"))

        res_pfx = parse_profile_input("github:torvalds")
        self.assertEqual(res_pfx, ("GitHub", "torvalds", "https://github.com/torvalds"))

        res_words = parse_profile_input("x elonmusk")
        self.assertEqual(res_words, ("X (Twitter)", "elonmusk", "https://x.com/elonmusk"))

        res_at = parse_profile_input("@cristiano")
        self.assertEqual(res_at, ("Instagram", "cristiano", "https://www.instagram.com/cristiano/"))

        # 3. detect_link_type and detect_platform
        self.assertEqual(detect_link_type("https://instagram.com/cristiano"), "profile")
        self.assertEqual(detect_platform("https://instagram.com/cristiano"), "Instagram")
        self.assertEqual(detect_link_type("https://github.com/torvalds"), "profile")
        self.assertEqual(detect_platform("https://github.com/torvalds"), "GitHub")
        self.assertEqual(detect_link_type("https://t.me/durov"), "profile")
        self.assertEqual(detect_platform("https://t.me/durov"), "Telegram")

        # 4. Bot command callable
        try:
            import bot
            self.assertTrue(callable(bot.profile_command))
        except ModuleNotFoundError:
            pass

        # 5. MediaDownloader._download_profile_avatar extraction and file saving
        md = MediaDownloader()
        import io
        import tempfile
        from PIL import Image
        img_buf = io.BytesIO()
        Image.new("RGB", (64, 64), color="navy").save(img_buf, format="JPEG")
        valid_jpeg_bytes = img_buf.getvalue()

        with tempfile.TemporaryDirectory() as td:
            with patch("downloader.cffi_requests", None), patch("requests.get") as mock_get:
                mock_resp = mock.MagicMock()
                mock_resp.status_code = 200
                mock_resp.json.return_value = {
                    "name": "Linus Torvalds",
                    "avatar_url": "https://avatars.githubusercontent.com/u/1024025?v=4",
                    "bio": "Creator of Linux",
                }
                fake_img = mock.MagicMock()
                fake_img.status_code = 200
                fake_img.headers = {"content-type": "image/jpeg"}
                fake_img.content = valid_jpeg_bytes
                mock_get.side_effect = [mock_resp, fake_img]

                res = md._download_profile_avatar("GitHub", "torvalds", "https://github.com/torvalds", Path(td))
                self.assertEqual(res["type"], "photo")
                self.assertTrue(res["is_profile"])
                self.assertEqual(res["platform"], "GitHub")
                self.assertEqual(res["username"], "torvalds")
                self.assertIn("Linus Torvalds", res["title"])
                self.assertTrue(res["file_path"].exists())

    def test_enhance_profile_avatar(self):
        import tempfile
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "lowres_avatar.jpg"
            # Create a 150x150 small avatar
            Image.new("RGB", (150, 150), (200, 100, 50)).save(img_path, "JPEG")
            self.assertTrue(img_path.exists())
            
            # Enhance to HD (1080 min dimension)
            enhanced = enhance_profile_avatar(img_path, min_dimension=1080)
            self.assertTrue(enhanced.exists())
            with Image.open(enhanced) as im:
                self.assertGreaterEqual(im.width, 1080)
                self.assertGreaterEqual(im.height, 1080)

            # Native 1080x1080 JPEG must stay byte-identical (no destructive re-encode)
            hd_path = Path(td) / "native_hd.jpg"
            Image.new("RGB", (1080, 1080), (40, 120, 200)).save(hd_path, "JPEG", quality=98)
            orig_bytes = hd_path.read_bytes()
            from downloader import sanitize_image_file
            sanitized_hd = sanitize_image_file(hd_path)
            self.assertEqual(sanitized_hd.read_bytes(), orig_bytes)
            enhanced_hd = enhance_profile_avatar(sanitized_hd, min_dimension=1080)
            self.assertEqual(enhanced_hd.read_bytes(), orig_bytes)

    def test_reddit_helpers(self):
        self.assertTrue(is_reddit_url("https://www.reddit.com/r/funny/comments/12345/title/"))
        self.assertTrue(is_reddit_url("https://reddit.com/r/videos/comments/abc/"))
        self.assertTrue(is_reddit_url("https://redd.it/12345"))
        self.assertTrue(is_reddit_url("https://v.redd.it/zv89llsvexdz"))
        self.assertTrue(is_reddit_url("https://i.redd.it/sample_pic.jpg"))
        self.assertTrue(is_reddit_url("https://vxreddit.com/comments/12345"))
        self.assertFalse(is_reddit_url("https://youtube.com/watch?v=123"))
        self.assertFalse(is_reddit_url("https://instagram.com/p/123"))
        self.assertFalse(is_reddit_url("https://twitter.com/user/status/123"))

        self.assertEqual(extract_reddit_video_id("https://v.redd.it/zv89llsvexdz"), "zv89llsvexdz")
        self.assertEqual(extract_reddit_video_id("https://v.redd.it/zv89llsvexdz/HLSPlaylist.m3u8"), "zv89llsvexdz")
        self.assertEqual(extract_reddit_video_id("https://www.reddit.com/video/zv89llsvexdz"), "zv89llsvexdz")
        self.assertEqual(extract_reddit_video_id("https://www.reddit.com/r/videos/comments/6rrwyj/that_small_heart_attack/"), "6rrwyj")
        self.assertEqual(extract_reddit_video_id("https://redd.it/6rrwyj"), "6rrwyj")

        # extract_v_reddit_id checks
        self.assertEqual(extract_v_reddit_id("https://v.redd.it/zv89llsvexdz"), "zv89llsvexdz")
        self.assertEqual(extract_v_reddit_id("https://v.redd.it/zv89llsvexdz/HLSPlaylist.m3u8"), "zv89llsvexdz")
        self.assertEqual(extract_v_reddit_id("https://www.reddit.com/video/zv89llsvexdz"), "zv89llsvexdz")
        self.assertIsNone(extract_v_reddit_id("https://www.reddit.com/r/videos/comments/6rrwyj/that_small_heart_attack/"))
        self.assertIsNone(extract_v_reddit_id("https://redd.it/6rrwyj"))

        # resolve_reddit_url checks
        self.assertEqual(resolve_reddit_url("https://v.redd.it/zv89llsvexdz"), "https://v.redd.it/zv89llsvexdz")
        self.assertEqual(resolve_reddit_url("https://i.redd.it/abc123xyz.jpg"), "https://i.redd.it/abc123xyz.jpg")
        self.assertEqual(resolve_reddit_url("https://www.reddit.com/r/funny/comments/12345/title/"), "https://www.reddit.com/r/funny/comments/12345/title/")
        from unittest.mock import patch, MagicMock
        with patch("requests.head") as mock_head:
            mock_resp = MagicMock()
            mock_resp.status_code = 307
            mock_resp.headers = {"Location": "https://www.reddit.com/r/memes/comments/xyz123/canonical/"}
            mock_head.return_value = mock_resp
            resolved = resolve_reddit_url("https://www.reddit.com/r/memes/s/abc123xyz")
            self.assertEqual(resolved, "https://www.reddit.com/r/memes/comments/xyz123/canonical/")

    def test_reddit_photo_download_mock(self):
        from unittest.mock import patch, MagicMock
        import tempfile
        from PIL import Image

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            sample_img = temp_path / "sample.jpg"
            Image.new("RGB", (50, 50), color="blue").save(sample_img, format="JPEG")
            img_bytes = sample_img.read_bytes()

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.iter_content.return_value = [img_bytes]
            mock_resp.content = img_bytes

            with patch("downloader.requests.get", return_value=mock_resp):
                res = d._download_reddit("https://i.redd.it/sample_img.jpg", temp_path)
                self.assertIsNotNone(res)
                self.assertEqual(res["type"], "photo")
                self.assertEqual(res["uploader"], "Reddit")
                self.assertTrue(Path(res["file_path"]).exists())

    def test_reddit_gallery_download_mock(self):
        from unittest.mock import patch, MagicMock
        import tempfile
        from PIL import Image

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            sample_img = temp_path / "sample.jpg"
            Image.new("RGB", (50, 50), color="red").save(sample_img, format="JPEG")
            img_bytes = sample_img.read_bytes()

            html_content = """
            <html>
                <head>
                    <meta property="og:title" content="Awesome Art Gallery" />
                    <meta property="og:image" content="https://i.redd.it/img1.jpg" />
                    <meta property="og:image" content="https://i.redd.it/img2.jpg" />
                </head>
            </html>
            """

            mock_html_resp = MagicMock()
            mock_html_resp.status_code = 200
            mock_html_resp.text = html_content

            mock_img_resp = MagicMock()
            mock_img_resp.status_code = 200
            mock_img_resp.content = img_bytes

            def mock_get(url, *args, **kwargs):
                if "vxreddit.com" in url:
                    return mock_html_resp
                elif "rapidsave.com" in url:
                    r = MagicMock()
                    r.status_code = 404
                    return r
                return mock_img_resp

            with patch("downloader.requests.get", side_effect=mock_get):
                res = d._download_reddit("https://www.reddit.com/gallery/1gl333m", temp_path)
                self.assertIsNotNone(res)
                self.assertEqual(res["type"], "album")
                self.assertEqual(res["title"], "Awesome Art Gallery")
                self.assertEqual(len(res["file_paths"]), 2)
                for p in res["file_paths"]:
                    self.assertTrue(Path(p).exists())

    def test_reddit_video_download_mock(self):
        from unittest.mock import patch, MagicMock
        import tempfile

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            mock_video = temp_path / "test_video.mp4"
            mock_video.write_bytes(b"dummy mp4 video bytes" * 100)

            mock_rs_html = """
            <html>
                <body>
                    <h2>Funniest Clip Ever</h2>
                    <a class="downloadbutton" href="https://sd.rapidsave.com/download.php?permalink=...&video_url=https://v.redd.it/zv89llsvexdz/DASH_2_4_M?source=fallback">Download</a>
                </body>
            </html>
            """
            mock_rs_resp = MagicMock()
            mock_rs_resp.status_code = 200
            mock_rs_resp.text = mock_rs_html

            def mock_ytdlp(url, t_dir, **kwargs):
                return {
                    "type": "video",
                    "file_path": mock_video,
                    "file_paths": [mock_video],
                    "dir_path": t_dir,
                    "title": "HLSPlaylist",
                    "uploader": "Reddit",
                    "duration": 12,
                    "thumbnail": None,
                    "thumb_file": None,
                    "filesize_mb": 0.5,
                }

            with patch("downloader.requests.get", return_value=mock_rs_resp):
                with patch.object(d, "_download_ytdlp", side_effect=mock_ytdlp):
                    res = d._download_reddit("https://www.reddit.com/r/videos/comments/6rrwyj/test/", temp_path)
                    self.assertIsNotNone(res)
                    self.assertEqual(res["type"], "video")
                    self.assertEqual(res["title"], "Funniest Clip Ever")
                    self.assertEqual(res["platform"], "Reddit")

    def test_reddit_audio_download_mock(self):
        from unittest.mock import patch, MagicMock
        import tempfile

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            mock_mp3 = temp_path / "test_audio.mp3"
            mock_mp3.write_bytes(b"dummy mp3 audio bytes" * 100)

            mock_rs_html = """
            <html>
                <body>
                    <a class="downloadbutton" href="https://sd.rapidsave.com/download.php?permalink=...&video_url=https://v.redd.it/zv89llsvexdz/DASH_2_4_M?source=fallback">Download</a>
                </body>
            </html>
            """
            mock_rs_resp = MagicMock()
            mock_rs_resp.status_code = 200
            mock_rs_resp.text = mock_rs_html

            class MockYtdl:
                def __init__(self, opts):
                    self.opts = opts
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def extract_info(self, url, download=True):
                    return {"duration": 15}

            with patch("downloader.requests.get", return_value=mock_rs_resp):
                with patch("downloader.yt_dlp.YoutubeDL", MockYtdl):
                    res = d._download_reddit_audio("https://www.reddit.com/r/videos/comments/6rrwyj/test/", temp_path)
                    self.assertIsNotNone(res)
                    self.assertEqual(res["type"], "audio")
                    self.assertEqual(res["duration"], 15)
                    self.assertTrue(Path(res["file_path"]).exists())

    def test_reddit_audio_silent_video_detection(self):
        """Verify that silent Reddit videos (audio_url=false) raise DownloaderError clearly."""
        from unittest.mock import patch, MagicMock
        import tempfile

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            mock_rs_html = """
            <html>
                <body>
                    <h2 class="text-truncate">Silent Meme Video</h2>
                    <a class="downloadbutton" href="https://sd.rapidsave.com/download.php?permalink=...&video_url=https://v.redd.it/xyz/DASH_720.mp4&audio_url=false">Download</a>
                </body>
            </html>
            """
            mock_rs_resp = MagicMock()
            mock_rs_resp.status_code = 200
            mock_rs_resp.text = mock_rs_html

            with patch("downloader.requests.get", return_value=mock_rs_resp):
                with patch("downloader.requests.head", side_effect=Exception("Connection refused")):
                    with patch("downloader.yt_dlp.YoutubeDL", side_effect=Exception("mocked skip")):
                        with patch.object(d, "_download_reddit", return_value=None):
                            with self.assertRaises(DownloaderError) as cm:
                                d._download_reddit_audio("https://www.reddit.com/r/videos/comments/6rrwyj/silent/", temp_path)
                            self.assertIn("silent video", str(cm.exception).lower())

    def test_extract_webpage_article_mock(self):
        """Verify news article OpenGraph metadata extraction."""
        from unittest.mock import patch, MagicMock
        from PIL import Image
        import io
        import tempfile

        buf = io.BytesIO()
        Image.new("RGB", (100, 100), color="red").save(buf, format="JPEG")
        fake_img_bytes = buf.getvalue()

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            mock_html = """
            <html>
                <head>
                    <meta property="og:title" content="Breaking News: Major Discovery">
                    <meta property="og:description" content="Scientists announced a historic breakthrough today.">
                    <meta property="og:site_name" content="Tech Daily">
                    <meta property="og:image" content="https://techdaily.com/lead.jpg">
                </head>
                <body><p>Article content</p></body>
            </html>
            """
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.text = mock_html
            mock_resp.content = fake_img_bytes

            with patch("downloader.requests.get", return_value=mock_resp):
                res = d._extract_webpage_article("https://techdaily.com/article/123", temp_path)
                self.assertIsNotNone(res)
                self.assertEqual(res["type"], "article")
                self.assertEqual(res["title"], "Breaking News: Major Discovery")
                self.assertEqual(res["description"], "Scientists announced a historic breakthrough today.")
                self.assertEqual(res["uploader"], "Tech Daily")

    def test_download_direct_image_mock(self):
        """Verify direct image (.jpg/.png) download bypasses yt-dlp."""
        from unittest.mock import patch, MagicMock
        from PIL import Image
        import io
        import tempfile

        buf = io.BytesIO()
        Image.new("RGB", (100, 100), color="blue").save(buf, format="JPEG")
        fake_img_bytes = buf.getvalue()

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.content = fake_img_bytes
            mock_resp.iter_content = MagicMock(return_value=[fake_img_bytes])

            with patch("downloader.requests.get", return_value=mock_resp):
                res = d._download_direct_image("https://example.com/nature.jpg", temp_path)
                self.assertIsNotNone(res)
                self.assertEqual(res["type"], "photo")
                self.assertTrue(Path(res["file_path"]).exists())

    def test_reddit_domains_and_schemes(self):
        """Verify all Reddit domains, smart links, and schemes (http, https, www, bare) match."""
        test_urls = [
            "https://www.reddit.com/r/funny/comments/123/title/",
            "http://reddit.com/r/pics/comments/456/",
            "www.reddit.com/r/funny/comments/789/",
            "reddit.com/r/aww/comments/abc/",
            "https://redd.it/12345",
            "https://v.redd.it/xyz",
            "https://i.redd.it/pic.jpg",
            "https://preview.redd.it/preview.png",
            "https://reddit.app.link/smartlink",
            "https://www.reddit.com/r/memes/s/share123",
        ]
        for u in test_urls:
            self.assertTrue(is_reddit_url(u), f"Failed to match: {u}")
        self.assertFalse(is_reddit_url("https://youtube.com/watch?v=123"))
        self.assertFalse(is_reddit_url("https://instagram.com/p/123"))

    def test_reddit_gallery_mock(self):
        """Test gallery detection and download mock."""
        from unittest.mock import patch, MagicMock
        import tempfile
        import json
        from PIL import Image

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            img1 = temp_path / "img1.jpg"
            img2 = temp_path / "img2.jpg"
            with Image.new("RGB", (400, 300), color="blue") as im:
                im.save(img1, "JPEG")
                im.save(img2, "JPEG")

            def mock_get(url, *args, **kwargs):
                resp = MagicMock()
                resp.status_code = 200
                if "gallery" in url:
                    resp.text = json.dumps(["https://preview.redd.it/a.jpg", "https://preview.redd.it/b.jpg"])
                elif "title" in url:
                    resp.text = "Cool 3D Gallery"
                elif "preview.redd.it" in url or "i.redd.it" in url:
                    resp.content = img1.read_bytes()
                else:
                    resp.text = "OK"
                return resp

            with patch("downloader.requests.get", side_effect=mock_get):
                res = d._download_reddit("https://www.reddit.com/r/blender/comments/1basx0i/test/", temp_path)
                self.assertIsNotNone(res)
                self.assertEqual(res["type"], "album")
                self.assertEqual(res["title"], "Cool 3D Gallery")
                self.assertEqual(len(res["file_paths"]), 2)

    def test_github_helpers(self):
        self.assertTrue(is_github_url("https://github.com/rahilanw4r/snipptes.git"))
        self.assertTrue(is_github_url("https://github.com/rahilanw4r/snipptes"))
        self.assertTrue(is_github_url("https://raw.githubusercontent.com/user/repo/main/README.md"))
        self.assertFalse(is_github_url("https://reddit.com/r/funny"))
        self.assertEqual(detect_platform("https://github.com/rahilanw4r/snipptes.git"), "GitHub")

    def test_github_download_mock(self):
        from unittest.mock import patch, MagicMock
        import tempfile

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.iter_content = lambda chunk_size: [b"PK\x03\x04dummy_zip_content" * 10]

            with patch("downloader.requests.get", return_value=mock_resp):
                res = d._download_github("https://github.com/rahilanw4r/snipptes.git", temp_path)
                self.assertIsNotNone(res)
                self.assertEqual(res["type"], "document")
                self.assertEqual(res["platform"], "GitHub")
                self.assertEqual(res["uploader"], "rahilanw4r")
                self.assertTrue(Path(res["file_path"]).exists())

    def test_reddit_safety_guard_in_ytdlp(self):
        """Verify _download_ytdlp automatically intercepts and delegates Reddit URLs."""
        from unittest.mock import patch
        import tempfile

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            with patch.object(d, "_download_reddit", return_value={"type": "video", "title": "Guarded Reddit Video"}):
                res = d._download_ytdlp("https://www.reddit.com/r/videos/comments/6rrwyj/test/", temp_path)
                self.assertIsNotNone(res)
                self.assertEqual(res["title"], "Guarded Reddit Video")

    def test_article_extractor_rejects_media_platforms(self):
        """Verify _extract_webpage_article never extracts articles from media or social platforms."""
        import tempfile
        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            media_urls = [
                "https://www.instagram.com/reel/C-5oIqKx0Xh/",
                "https://v.redd.it/zv89llsvexdz",
                "https://youtu.be/dQw4w9WgXcQ",
                "https://www.tiktok.com/@user/video/123456789",
                "https://twitter.com/user/status/123456789",
                "https://pin.it/abc1234",
            ]
            for url in media_urls:
                self.assertIsNone(d._extract_webpage_article(url, temp_path))

    def test_twitter_highest_quality_and_orig_photo(self):
        """Test Twitter/X download selects highest bitrate MP4 variant and orig photo quality."""
        import tempfile
        from unittest.mock import patch, MagicMock

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)

            fake_video_json = {
                "tweet": {
                    "text": "SpaceX Starship test launch",
                    "author": {"name": "SpaceX"},
                    "media": {
                        "all": [
                            {
                                "type": "video",
                                "url": "https://video.twimg.com/default_720p.mp4",
                                "duration": 15,
                                "formats": [
                                    {"url": "https://video.twimg.com/playlist.m3u8", "container": "m3u8"},
                                    {"url": "https://video.twimg.com/vid_480p.mp4", "bitrate": 256000, "container": "mp4"},
                                    {"url": "https://video.twimg.com/vid_1080p.mp4", "bitrate": 10368000, "container": "mp4"},
                                    {"url": "https://video.twimg.com/vid_4k.mp4", "bitrate": 25128000, "container": "mp4"},
                                ],
                            }
                        ]
                    },
                }
            }

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = fake_video_json

            mock_stream_resp = MagicMock()
            mock_stream_resp.status_code = 200
            mock_stream_resp.iter_content.return_value = [b"mock video data 4k"]

            downloaded_urls = []

            def fake_get(url, *args, **kwargs):
                if "api.fxtwitter.com" in url:
                    return mock_resp
                downloaded_urls.append(url)
                return mock_stream_resp

            with patch("requests.get", side_effect=fake_get):
                res = d._download_twitter("https://x.com/SpaceX/status/1234567890", temp_path)

            self.assertIsNotNone(res)
            self.assertEqual(res["type"], "video")
            self.assertEqual(res["title"], "SpaceX Starship test launch")
            self.assertIn("https://video.twimg.com/vid_4k.mp4", downloaded_urls)

            # Test 2: Photo upgrade to name=orig
            fake_photo_json = {
                "tweet": {
                    "text": "SpaceX Launch Photo",
                    "author": {"name": "SpaceX"},
                    "media": {
                        "photos": [
                            {"url": "https://pbs.twimg.com/media/G12345?format=jpg&name=medium"}
                        ]
                    },
                }
            }
            mock_photo_resp = MagicMock()
            mock_photo_resp.status_code = 200
            mock_photo_resp.json.return_value = fake_photo_json

            # Generate valid 100x100 JPEG image bytes
            import io
            from PIL import Image as PILImage
            img_buf = io.BytesIO()
            PILImage.new("RGB", (100, 100), color="blue").save(img_buf, format="JPEG")
            mock_img_content = img_buf.getvalue()
            mock_img_resp = MagicMock()
            mock_img_resp.status_code = 200
            mock_img_resp.content = mock_img_content

            photo_download_urls = []

            def fake_photo_get(url, *args, **kwargs):
                if "api.fxtwitter.com" in url:
                    return mock_photo_resp
                photo_download_urls.append(url)
                return mock_img_resp

            with patch("requests.get", side_effect=fake_photo_get):
                pres = d._download_twitter("https://x.com/SpaceX/status/9876543210", temp_path)

            self.assertIsNotNone(pres)
            self.assertEqual(pres["type"], "photo")
            self.assertIn("https://pbs.twimg.com/media/G12345?format=jpg&name=orig", photo_download_urls)

    def test_twitter_size_aware_variant_selection_prevents_413(self):
        """Test Twitter selects highest variant that fits under upload limit when oversized."""
        import tempfile
        from unittest.mock import patch, MagicMock

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)

            # 60s video where 4K (180MB) and 1080p (74MB) exceed 50MB, but 720p (15MB) fits
            fake_video_json = {
                "tweet": {
                    "text": "Long video clip",
                    "author": {"name": "TwitterUser"},
                    "media": {
                        "all": [
                            {
                                "type": "video",
                                "url": "https://video.twimg.com/default.mp4",
                                "duration": 60,
                                "formats": [
                                    {"url": "https://video.twimg.com/vid_480p.mp4", "bitrate": 800000, "container": "mp4"},
                                    {"url": "https://video.twimg.com/vid_720p.mp4", "bitrate": 2100000, "container": "mp4"},
                                    {"url": "https://video.twimg.com/vid_1080p.mp4", "bitrate": 10000000, "container": "mp4"},
                                    {"url": "https://video.twimg.com/vid_4k.mp4", "bitrate": 25000000, "container": "mp4"},
                                ],
                            }
                        ]
                    },
                }
            }

            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = fake_video_json

            mock_stream_resp = MagicMock()
            mock_stream_resp.status_code = 200
            mock_stream_resp.iter_content.return_value = [b"stream data"]

            downloaded_urls = []

            def fake_get(url, *args, **kwargs):
                if "api.fxtwitter.com" in url:
                    return mock_resp
                downloaded_urls.append(url)
                return mock_stream_resp

            with patch("config.LOCAL_BOT_API_URL", ""), patch("config.MAX_FILE_SIZE_MB", 50.0), patch("requests.get", side_effect=fake_get):
                res = d._download_twitter("https://x.com/TwitterUser/status/5555555555", temp_path)

            self.assertIsNotNone(res)
            self.assertEqual(res["type"], "video")
            # Should select 720p because 4K and 1080p would exceed 50MB limit on Cloud API
            self.assertIn("https://video.twimg.com/vid_720p.mp4", downloaded_urls)

    def test_local_api_manager_status(self):
        """Test local_api_manager status check and capability discovery."""
        import local_api_manager
        status = local_api_manager.get_local_api_status()
        self.assertIn("is_running", status)
        self.assertIn("max_upload_mb", status)
        self.assertIn("supports_2gb", status)
        self.assertIn("local_mode", status)

    def test_split_video_with_special_chars_and_safe_glob(self):
        """Test video auto-splitter with brackets in filename does not fail glob discovery."""
        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            temp_path = Path(td)
            dummy_video = temp_path / "video_[Special_ID-123].mp4"
            # Create a 2 MB dummy file
            dummy_video.write_bytes(b"0" * (2 * 1024 * 1024))
            
            # Target size of 0.8 MB forces splitting into >= 2 parts
            parts = d._split_video_into_parts(
                dummy_video,
                temp_path,
                target_part_size_mb=0.8,
                duration=60.0,
            )
            # Even if ffmpeg dummy copy fails, it must safely return a list containing files
            self.assertIsInstance(parts, list)
            self.assertTrue(len(parts) >= 1)

    def test_config_active_server_ceiling(self):
        """Test config dynamic max upload ceiling adapts to offline/online status."""
        self.assertIn(config.get_max_upload_mb(), (50.0, 2000.0))
        with patch.object(config, "is_local_api_active", return_value=False):
            self.assertEqual(config.get_max_upload_mb(), 50.0)
        with patch.object(config, "is_local_api_active", return_value=True), patch.object(config, "MAX_FILE_SIZE_MB", 2000.0):
            self.assertEqual(config.get_max_upload_mb(), 2000.0)

    def test_youtube_url_helpers_and_client_ladder(self):
        """Verify YouTube URL normalization, JS runtime opts, and modern client retry ladder."""
        self.assertTrue(is_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&si=abc123"))
        self.assertTrue(is_youtube_url("https://youtu.be/dQw4w9WgXcQ?si=xyz"))
        self.assertTrue(is_youtube_url("https://music.youtube.com/watch?v=dQw4w9WgXcQ"))
        self.assertFalse(is_youtube_url("https://instagram.com/reel/abc/"))

        cleaned = normalize_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&si=track123&feature=share&t=42")
        self.assertIn("v=dQw4w9WgXcQ", cleaned)
        self.assertIn("t=42", cleaned)
        self.assertNotIn("si=", cleaned)
        self.assertNotIn("feature=", cleaned)

        d = MediaDownloader()
        opts = d._get_ydl_base_opts(use_cookies=False, target_url="https://youtu.be/dQw4w9WgXcQ")
        self.assertTrue(opts["noplaylist"])
        self.assertIn("js_runtimes", opts)
        self.assertIn("ejs:github", opts["remote_components"])
        # Default YouTube attempt must NOT force deprecated android/ios/tv_embedded
        self.assertNotIn("youtube", opts.get("extractor_args", {}))

        attempts = d._get_ytdlp_attempts("https://youtu.be/dQw4w9WgXcQ")
        self.assertGreaterEqual(len(attempts), 4)
        all_clients = [c for a in attempts for c in (a.get("clients") or [])]
        self.assertNotIn("tv_embedded", all_clients)
        self.assertIn("visionos", all_clients)
        self.assertIn("tv_samsung", all_clients)

    def test_cleanup_stale_dirs(self):
        """Verify stale temporary download directories are purged safely."""
        import os
        import time as _time
        with tempfile.TemporaryDirectory() as td:
            d = MediaDownloader(download_dir=Path(td))
            stale = Path(td) / "tmp_old"
            fresh = Path(td) / "tmp_new"
            stale.mkdir()
            fresh.mkdir()
            old_ts = _time.time() - 10000
            os.utime(stale, (old_ts, old_ts))

            removed = d.cleanup_stale_dirs(max_age_seconds=3600)
            self.assertEqual(removed, 1)
            self.assertFalse(stale.exists())
            self.assertTrue(fresh.exists())

    def test_youtube_cobalt_video_and_audio_fallback_mock(self):
        """Verify Cobalt fallback works for both YouTube video and MP3 audio when yt-dlp is bot-blocked."""
        import asyncio
        import io
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color="red").save(buf, format="JPEG")
        fake_thumb_bytes = buf.getvalue()
        fake_media_bytes = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 1500

        with tempfile.TemporaryDirectory() as td:
            d = MediaDownloader(download_dir=Path(td))

            def mock_post(url, *args, **kwargs):
                resp = MagicMock()
                resp.status_code = 200
                body = kwargs.get("json", {})
                if body.get("downloadMode") == "audio":
                    resp.json.return_value = {
                        "status": "tunnel",
                        "url": "https://cobalt.example.com/tunnel/audio.mp3",
                        "filename": "test_song.mp3",
                    }
                else:
                    resp.json.return_value = {
                        "status": "tunnel",
                        "url": "https://cobalt.example.com/tunnel/video.mp4",
                        "filename": "test_video.mp4",
                    }
                return resp

            def mock_get(url, *args, **kwargs):
                resp = MagicMock()
                resp.status_code = 200
                if "oembed" in url:
                    resp.json.return_value = {
                        "title": "Test YouTube Video",
                        "author_name": "TestChannel",
                        "thumbnail_url": "https://i.ytimg.com/vi/abc/hqdefault.jpg",
                    }
                elif "ytimg.com" in url:
                    resp.content = fake_thumb_bytes
                else:
                    resp.headers = {"content-length": str(len(fake_media_bytes))}
                    resp.iter_content = lambda chunk_size: [fake_media_bytes]
                    resp.__enter__ = lambda s: s
                    resp.__exit__ = lambda s, *a: None
                return resp

            with patch("downloader.requests.post", side_effect=mock_post), patch("downloader.requests.get", side_effect=mock_get):
                # 1. Video fallback when _download_ytdlp raises bot-block error (mock pytubefix unavailable so Cobalt runs)
                with patch.object(d, "_download_ytdlp", side_effect=DownloaderError("YouTube blocked")):
                    with patch.object(d, "_download_youtube_pytubefix", return_value=None):
                        vid_res = asyncio.run(d.download_media("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
                        self.assertEqual(vid_res["type"], "video")
                        self.assertEqual(vid_res["title"], "Test YouTube Video")
                        self.assertEqual(vid_res["uploader"], "TestChannel")
                        self.assertTrue(Path(vid_res["file_path"]).exists())

                # 2. Audio fallback when _run_ytdlp_with_retries fails
                with patch.object(d, "_run_ytdlp_with_retries", return_value=(None, Exception("Sign in to confirm you're not a bot"))):
                    with patch.object(d, "_download_youtube_pytubefix", return_value=None):
                        aud_res = asyncio.run(d.download_audio("https://youtu.be/dQw4w9WgXcQ"))
                        self.assertEqual(aud_res["type"], "audio")
                        self.assertEqual(aud_res["title"], "Test YouTube Video")
                        self.assertEqual(aud_res["uploader"], "TestChannel")
                        self.assertTrue(Path(aud_res["file_path"]).exists())
                        self.assertTrue(Path(aud_res["thumb_file"]).exists())

    def test_split_file_and_unlimited_document_splitting(self):
        """Verify oversized non-video documents/archives are split cleanly into sequential parts."""
        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            big_doc = Path(td) / "archive.zip"
            big_doc.write_bytes(b"Z" * (2 * 1024 * 1024 + 500))  # ~2 MB
            parts = d._split_file_into_parts(big_doc, Path(td), target_part_size_mb=0.8)
            self.assertEqual(len(parts), 3)
            recombined = b"".join(p.read_bytes() for p in parts)
            self.assertEqual(recombined, big_doc.read_bytes())

    def test_twitter_syndication_and_threads_detection(self):
        """Verify Twitter syndication mediaDetails parsing and threads.com detection."""
        self.assertEqual(detect_platform("https://www.threads.com/@zuck/post/abc123"), "Threads")
        self.assertEqual(detect_link_type("https://www.threads.com/@zuck/post/abc123"), "social")

        d = MediaDownloader()
        with tempfile.TemporaryDirectory() as td:
            syn_json = {
                "text": "Syndication video test",
                "user": {"name": "TestAccount", "screen_name": "testacct"},
                "mediaDetails": [
                    {
                        "type": "video",
                        "media_url_https": "https://pbs.twimg.com/thumb.jpg",
                        "video_info": {
                            "duration_millis": 12000,
                            "variants": [
                                {"bitrate": 832000, "content_type": "video/mp4", "url": "https://video.twimg.com/v720.mp4"},
                            ],
                        },
                    }
                ],
            }
            mock_api_resp = MagicMock()
            mock_api_resp.status_code = 200
            mock_api_resp.json.return_value = syn_json

            mock_vid_resp = MagicMock()
            mock_vid_resp.status_code = 200
            mock_vid_resp.iter_content.return_value = [b"mp4bytes"]

            def fake_get(u, *args, **kwargs):
                if "syndication" in u:
                    return mock_api_resp
                if "fxtwitter" in u or "vxtwitter" in u:
                    r404 = MagicMock()
                    r404.status_code = 404
                    return r404
                return mock_vid_resp

            with patch("requests.get", side_effect=fake_get):
                res = d._download_twitter("https://x.com/testacct/status/123456789", Path(td))
                self.assertIsNotNone(res)
                self.assertEqual(res["type"], "video")
                self.assertEqual(res["title"], "Syndication video test")
                self.assertEqual(res["uploader"], "TestAccount")

    def test_youtube_video_id_and_pot_provider_registration(self):
        """Verify YouTube ID extraction across watch/shorts/live/youtu.be and BotGuard PoToken registration."""
        self.assertEqual(extract_youtube_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(extract_youtube_video_id("https://youtu.be/jNQXAC9IVRw?t=5"), "jNQXAC9IVRw")
        self.assertEqual(extract_youtube_video_id("https://www.youtube.com/shorts/aqz-KE-bpKQ?feature=share"), "aqz-KE-bpKQ")
        self.assertEqual(extract_youtube_video_id("https://www.youtube.com/live/5qap5aO4i9A"), "5qap5aO4i9A")
        self.assertIsNone(extract_youtube_video_id("https://example.com/watch"))

        from downloader import _register_embedded_botguard_pot_provider
        self.assertTrue(_register_embedded_botguard_pot_provider())

    def test_youtube_piped_and_invidious_relay_fallbacks_mock(self):
        """Verify Piped (Range fallback) and Invidious (local=true + Referer) bypass engines."""
        fake_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 1500

        with tempfile.TemporaryDirectory() as td:
            d = MediaDownloader(download_dir=Path(td))
            seen_headers = []

            def fake_get(url, *args, **kwargs):
                hdrs = kwargs.get("headers") or {}
                seen_headers.append((url, dict(hdrs)))
                resp = MagicMock()
                resp.__enter__ = lambda s: s
                resp.__exit__ = lambda s, *a: None

                if "/streams/" in url:
                    resp.status_code = 200
                    resp.json.return_value = {
                        "title": "Piped Relay Video",
                        "uploader": "PipedChannel",
                        "duration": 19,
                        "videoStreams": [
                            {
                                "quality": "720p",
                                "mimeType": "video/mp4",
                                "videoOnly": False,
                                "url": "https://proxy.piped.example/videoplayback?id=1",
                            }
                        ],
                        "audioStreams": [
                            {
                                "quality": "128 kbps",
                                "mimeType": "audio/mp4",
                                "bitrate": 128000,
                                "url": "https://proxy.piped.example/audioplayback?id=1",
                            }
                        ],
                    }
                    return resp

                if "/api/v1/videos/" in url:
                    resp.status_code = 200
                    resp.json.return_value = {
                        "title": "Invidious Relay Video",
                        "author": "InvChannel",
                        "lengthSeconds": 25,
                        "formatStreams": [
                            {
                                "qualityLabel": "720p",
                                "type": "video/mp4; codecs=\"avc1\"",
                                "url": "/videoplayback?id=inv1&itag=22&local=true",
                            }
                        ],
                        "adaptiveFormats": [],
                    }
                    return resp

                # Simulate proxy rejecting un-ranged GET with 403, then returning 206 on Range request
                if "proxy.piped.example" in url and "Range" not in hdrs:
                    resp.status_code = 403
                    resp.headers = {"Content-Type": "text/plain"}
                    return resp

                resp.status_code = 206 if "Range" in hdrs else 200
                resp.headers = {
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(fake_mp4)),
                    "Content-Range": f"bytes 0-{len(fake_mp4) - 1}/{len(fake_mp4)}",
                }
                resp.iter_content = lambda chunk_size=0: [fake_mp4]
                return resp

            with patch.object(d, "_get_piped_instances", return_value=["https://api.piped.example"]), \
                 patch.object(d, "_get_invidious_instances", return_value=["https://inv.example"]), \
                 patch("downloader.requests.get", side_effect=fake_get):

                # 1. Cascading fallback skips pytubefix & Invidious & Cobalt -> succeeds via Piped with Range retry
                with patch.object(d, "_download_youtube_pytubefix", return_value=None), \
                     patch.object(d, "_download_youtube_invidious", return_value=None), \
                     patch.object(d, "_download_youtube_cobalt", return_value=None):
                    piped_res = d._download_youtube_fallbacks("https://www.youtube.com/watch?v=jNQXAC9IVRw", Path(td))
                    self.assertIsNotNone(piped_res)
                    self.assertEqual(piped_res["type"], "video")
                    self.assertEqual(piped_res["title"], "Piped Relay Video")
                    self.assertTrue(Path(piped_res["file_path"]).exists())

                # 2. Relay-first order invokes Invidious with Origin/Referer headers cleanly
                with patch.object(d, "_download_youtube_pytubefix", return_value=None), \
                     patch.object(d, "_download_youtube_cobalt", return_value=None), \
                     patch.object(d, "_download_youtube_piped", return_value=None):
                    inv_res = d._download_youtube_fallbacks("https://www.youtube.com/watch?v=jNQXAC9IVRw", Path(td))
                self.assertIsNotNone(inv_res)
                self.assertEqual(inv_res["type"], "video")
                self.assertEqual(inv_res["title"], "Invidious Relay Video")
                inv_dl_hdrs = [h for u, h in seen_headers if "inv.example/videoplayback" in u]
                self.assertTrue(inv_dl_hdrs)
                self.assertEqual(inv_dl_hdrs[0].get("Referer"), "https://inv.example/")

    def test_terabox_cookieless_hls_and_worker_mock(self):
        """Verify cookie-less TeraBox HLS segment discovery + TS remux and worker document fallback."""
        import subprocess
        from downloader import FFMPEG_EXE

        with tempfile.TemporaryDirectory() as td:
            d = MediaDownloader(download_dir=Path(td))
            seg_ts_path = Path(td) / "real_seg.ts"
            subprocess.run(
                [FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.5", "-f", "mpegts", str(seg_ts_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            fake_ts = seg_ts_path.read_bytes()

            # 1. Cookie-less HLS pipeline test (direct dlink missing -> /api/shorturlinfo -> /share/streaming -> TS segments)
            fake_sess = MagicMock()

            def fake_sess_get(url, **kwargs):
                resp = MagicMock()
                resp.url = url
                if "/wap/share/filelist" in url:
                    resp.status_code = 200
                    resp.text = 'fn%28%22AABBCCDD1122%22%29&dp-logid=1234567890'
                    return resp
                if "/api/shorturlinfo" in url:
                    resp.status_code = 200
                    resp.json.return_value = {
                        "errno": 0,
                        "shareid": 998877,
                        "uk": 11223344,
                        "sign": "deadbeef",
                        "timestamp": 1796680000,
                        "list": [{
                            "fs_id": "556677",
                            "isdir": "0",
                            "category": "1",
                            "dlink": "",
                            "server_filename": "demo_clip.mp4",
                            "size": "12345",
                            "thumbs": {"url3": "https://img.example/t.jpg"},
                        }],
                    }
                    return resp
                if "/share/list" in url or "/share/download" in url:
                    resp.status_code = 200
                    resp.json.return_value = {"errno": 460020, "errmsg": "need verify"}
                    return resp
                if "/share/streaming" in url:
                    resp.status_code = 200
                    if "M3U8_AUTO_480" in url:
                        resp.text = (
                            "#EXTM3U\n#EXT-X-TARGETDURATION:15\n#EXTINF:10,\n"
                            "https://v4.cdn.example/video/hash_0_ts/abc?ts_size=1024&range=0-511&len=512\n"
                        )
                    else:
                        resp.text = '{"errno":130}'
                    return resp
                if "v4.cdn.example" in url:
                    resp.status_code = 200
                    resp.content = fake_ts
                    return resp
                resp.status_code = 404
                resp.text = ""
                resp.json.return_value = {}
                return resp

            fake_sess.get.side_effect = fake_sess_get
            fake_sess.head.return_value = MagicMock(status_code=200, url="https://1024terabox.com/s/1testHLS")

            with patch.object(MediaDownloader, "_create_cloud_session", return_value=fake_sess), \
                 patch.object(MediaDownloader, "_load_terabox_ndus", return_value=""), \
                 patch.object(MediaDownloader, "_get_file_duration", return_value=5), \
                 patch.object(MediaDownloader, "_extract_video_thumbnail", return_value=None):
                res = d._download_terabox("https://1024terabox.com/s/1testHLS", Path(td))
                self.assertEqual(res["type"], "video")
                self.assertEqual(res["uploader"], "TeraBox")
                self.assertTrue(Path(res["file_path"]).exists())

            # 2. Worker gateway returning a non-video .zip archive classifies accurately as "document"
            fake_sess2 = MagicMock()
            fake_sess2.head.return_value = MagicMock(status_code=200, url="https://terabox.com/s/1docTest")

            def worker_get(url, **kwargs):
                resp = MagicMock()
                resp.url = url
                if "tbx.example/api/browse" in url:
                    resp.status_code = 200
                    resp.json.return_value = {
                        "ok": True,
                        "dirs": [],
                        "files": [{"fs_id": "901", "server_filename": "bundle.zip", "size": 512}],
                    }
                    return resp
                resp.status_code = 404
                resp.text = ""
                resp.json.return_value = {}
                return resp

            def worker_post(url, **kwargs):
                resp = MagicMock()
                resp.status_code = 200
                resp.json.return_value = {"url": "https://cdn.example/bundle.zip", "filename": "bundle.zip"}
                return resp

            fake_sess2.get.side_effect = worker_get
            fake_sess2.post.side_effect = worker_post

            dl_resp = MagicMock()
            dl_resp.status_code = 200
            dl_resp.headers = {"content-type": "application/zip", "content-length": "4"}
            dl_resp.iter_content.return_value = [b"PK\x03\x04"]
            dl_resp.__enter__ = lambda s: s
            dl_resp.__exit__ = lambda s, *a: None

            with patch.object(MediaDownloader, "_create_cloud_session", return_value=fake_sess2), \
                 patch.object(MediaDownloader, "_load_terabox_ndus", return_value=""), \
                 patch.object(MediaDownloader, "_get_terabox_worker_config", return_value={"base": "https://tbx.example", "key": "k", "workers": [], "wkey": ""}), \
                 patch("downloader.requests.get", return_value=dl_resp):
                doc_res = d._download_terabox("https://terabox.com/s/1docTest", Path(td))
                self.assertEqual(doc_res["type"], "document")
                self.assertEqual(doc_res["title"], "bundle.zip")

    def test_diskwala_smart_resolver_and_meta_mock(self):
        """Verify DiskWala temp_info dead-link check, custom fileInfo schema, and relative /api/stream normalization."""
        import subprocess
        from downloader import FFMPEG_EXE

        with tempfile.TemporaryDirectory() as td:
            d = MediaDownloader(download_dir=Path(td))
            mp4_src = Path(td) / "dw_src.mp4"
            subprocess.run(
                [FFMPEG_EXE, "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.5", str(mp4_src)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
            fake_mp4 = mp4_src.read_bytes()

            # 1. Dead link reported by udapi.diskwala.com fails immediately without hitting third-party proxies
            with patch.object(MediaDownloader, "_extract_diskwala_meta", return_value=(None, True)):
                with self.assertRaises(DownloaderError) as ctx_err:
                    d._download_diskwala("https://www.diskwala.com/app/6aaf568817fa9fcfda4c128a", Path(td))
                self.assertIn("removed", str(ctx_err.exception).lower())

            # 2. Public gateway returning relative "/api/stream?sid=abc" is normalized with origin + download=1
            fake_sess = MagicMock()

            def gw_get(url, **kwargs):
                resp = MagicMock()
                if "thediskwala.com/api/diskwala-free" in url:
                    resp.status_code = 200
                    resp.json.return_value = {"success": True, "url": "/api/stream?sid=abc123", "title": "Sample Clip"}
                else:
                    resp.status_code = 404
                    resp.json.return_value = {}
                return resp

            fake_sess.get.side_effect = gw_get
            seen_dl_urls = []

            def fake_stream(url, headers=None, stream=False, timeout=0):
                seen_dl_urls.append(url)
                r = MagicMock()
                r.status_code = 200
                r.headers = {"content-type": "video/mp4", "content-length": str(len(fake_mp4))}
                r.iter_content.return_value = [fake_mp4]
                r.__enter__ = lambda s: s
                r.__exit__ = lambda s, *a: None
                return r

            with patch.object(MediaDownloader, "_create_cloud_session", return_value=fake_sess), \
                 patch.object(MediaDownloader, "_extract_diskwala_meta", return_value=({"name": "Original Clip", "size": len(fake_mp4), "extension": "mp4", "thumb": None}, False)), \
                 patch.object(config, "DISKWALA_API_URL", ""), \
                 patch("downloader.requests.get", side_effect=fake_stream):
                res = d._download_diskwala("https://www.diskwala.com/app/6aaf568817fa9fcfda4c128a", Path(td))
                self.assertEqual(res["type"], "video")
                self.assertEqual(seen_dl_urls[0], "https://thediskwala.com/api/stream?sid=abc123&download=1")
                self.assertTrue(Path(res["file_path"]).exists())

            # 3. Custom proxy returning nested fileInfo.url schema works cleanly
            fake_sess_custom = MagicMock()
            fake_sess_custom.post.return_value = MagicMock(
                status_code=200,
                json=lambda: {
                    "time_taken_in_sec": "4",
                    "fileInfo": {
                        "name": "CustomVideo.mkv",
                        "size": len(fake_mp4),
                        "extension": "mkv",
                        "url": "https://s3.cdn.example/CustomVideo.mkv",
                    },
                },
            )
            with patch.object(MediaDownloader, "_create_cloud_session", return_value=fake_sess_custom), \
                 patch.object(MediaDownloader, "_extract_diskwala_meta", return_value=(None, False)), \
                 patch.object(config, "DISKWALA_API_URL", "https://proxy.example/diskwala"), \
                 patch.object(config, "DISKWALA_API_KEY", "secret-key"), \
                 patch("downloader.requests.get", side_effect=fake_stream):
                res2 = d._download_diskwala("https://www.diskwala.com/app/6aaf568817fa9fcfda4c128a", Path(td))
                self.assertEqual(res2["title"], "CustomVideo.mkv")
                self.assertEqual(seen_dl_urls[-1], "https://s3.cdn.example/CustomVideo.mkv")

    def test_unlimited_2gb_and_duration_handling(self):
        """Bot imposes no download size or video duration cap and splits/uploads up to 2GB+."""
        d = MediaDownloader()

        # 1. Base yt-dlp options have zero filesize or duration match_filter caps
        opts = d._get_ydl_base_opts(use_cookies=False, target_url="https://www.youtube.com/watch?v=abc")
        self.assertNotIn("max_filesize", opts)
        self.assertNotIn("match_filter", opts)

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)

            # 2. Albums never fail on combined total size above 50 MB
            album_item = td_path / "album_big.mp4"
            with open(album_item, "wb") as f:
                f.seek(65 * 1024 * 1024 - 1)
                f.write(b"\0")
            with patch.object(config, "get_max_upload_mb", return_value=50.0):
                out_f, out_paths, compressed, is_split, final_mb = d._enforce_size_or_split(
                    album_item, td_path, duration=7200, media_type="album", platform_label="Instagram"
                )
            self.assertEqual(out_f, album_item)
            self.assertEqual(out_paths, [album_item])
            self.assertFalse(compressed)
            self.assertFalse(is_split)
            self.assertGreater(final_mb, 60.0)

            # 3. Pinterest oversized video delegates to _enforce_size_or_split instead of raising
            fake_pin_client = MagicMock()
            fake_pin_client.get_pin.return_value = {
                "ok": True,
                "author": {"username": "creator"},
                "pin": {
                    "id": "pin123",
                    "title": "Long Pin",
                    "media_type": "video",
                    "video": {
                        "duration": 180000,
                        "poster": "https://i.pinimg.com/poster.jpg",
                        "formats": [{"url": "https://v.pinimg.com/videos/mc/720p/aa/bb/cc.mp4", "quality": "V_720P"}],
                    },
                },
            }
            fake_vid_resp = MagicMock(
                status_code=200,
                iter_content=lambda chunk_size=131072: [b"\x00" * 1024],
            )
            part1 = td_path / "pin_part001.mp4"
            part2 = td_path / "pin_part002.mp4"
            part1.write_bytes(b"p1")
            part2.write_bytes(b"p2")
            with patch("downloader.Pinterest", return_value=fake_pin_client), \
                 patch("downloader.requests.get", return_value=fake_vid_resp), \
                 patch.object(d, "_enforce_size_or_split", return_value=(part1, [part1, part2], False, True, 88.0)) as mock_enforce:
                res = d._download_pinterest("https://www.pinterest.com/pin/123456/", td_path)
            self.assertEqual(mock_enforce.call_count, 1)
            self.assertTrue(res["is_split"])
            self.assertEqual(res["file_paths"], [part1, part2])

            # 4. Sparse-keyframe -c copy output triggers keyframe re-encode fallback in _split_video_into_parts
            big_vid = td_path / "sparse_keyframe.mp4"
            with open(big_vid, "wb") as f:
                f.seek(62 * 1024 * 1024 - 1)
                f.write(b"\0")

            def fake_ffmpeg_split(cmd, **kwargs):
                out_pat = cmd[-1]
                prefix = Path(out_pat).name.split("%03d")[0]
                # Forced-keyframe pass contains libx264; copy pass only emits 1 oversized file
                if "libx264" in cmd:
                    for idx in range(2):
                        p = td_path / f"{prefix}{idx:03d}.mp4"
                        with open(p, "wb") as f:
                            f.seek(31 * 1024 * 1024 - 1)
                            f.write(b"\0")
                else:
                    p0 = td_path / f"{prefix}000.mp4"
                    with open(p0, "wb") as f:
                        f.seek(62 * 1024 * 1024 - 1)
                        f.write(b"\0")
                return MagicMock(returncode=0, stderr="")

            with patch.object(config, "get_max_upload_mb", return_value=50.0), \
                 patch("downloader.subprocess.run", side_effect=fake_ffmpeg_split):
                parts = d._split_video_into_parts(big_vid, td_path, target_part_size_mb=44.0, duration=3600.0)
            self.assertEqual(len(parts), 2)

            # 5. Local Bot API server unlocks full 2000 MB (2 GB) single-file ceiling
            with patch.object(config, "is_local_api_active", return_value=True), \
                 patch.object(config, "MAX_FILE_SIZE_MB", 2000.0):
                self.assertEqual(config.get_max_upload_mb(), 2000.0)


if __name__ == "__main__":
    unittest.main()


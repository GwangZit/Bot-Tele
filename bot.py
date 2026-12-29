#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TikTokDown — Tải video/ảnh/nhạc TikTok / Facebook / Reels / Instagram / Threads
+ Theo dõi Follower TikTok tăng/giảm theo thời gian thực (/follow).
Tính năng:
- Chọn ngôn ngữ 🇻🇳 Tiếng Việt / 🇺🇸 English ngay khi bắt đầu (/start)
- Reply tin nhắn riêng dưới video/ảnh TikTok: <blockquote>@username + caption</blockquote> + Country: ...
- Theo dõi follower TikTok realtime (/follow, /unfollow, /following)
- HTTP Health Server (GET + HEAD) cho Render & UptimeRobot
- Ảnh chờ loading.JPG + Menu nút bấm xếp dọc giống TikArchive
- Caption Source ❖ Via (bấm được)
- Tối ưu URL Instagram + Cobalt API (20s) + fallback yt-dlp
- Đầy đủ lựa chọn Video / VideoGallery / Photos / Audio (MP3)
- Lệnh /status chỉ Admin (5086977961) mới dùng được, ẩn khỏi menu /start
"""
import os
import re
import sys
import glob
import html
import time
import uuid
import shutil
import asyncio
import logging
import tempfile
import threading
import subprocess
from http.server import HTTPServer, BaseHTTPRequestHandler

import requests
from telegram import (
    Update,
    InputMediaPhoto,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ---------------------------------------------------------------- cấu hình ---
TOKEN = os.getenv("BOT_TOKEN") or (sys.argv[1] if len(sys.argv) > 1 else "")
OWNER_ID = int(os.getenv("OWNER_ID", "5086977961"))
MAX_MB = 49
TIKTOK_API = "https://www.tikwm.com/api/"
COBALT_API = os.getenv("COBALT_API", "https://api.cobalt.tools/")
PROXY = os.getenv("PROXY")
COOKIES = os.getenv("IG_COOKIES")
LOADING_IMG = "loading.JPG"
START_TIME = time.time()
CHECK_INTERVAL = 60  # Kiểm tra follower mỗi 60 giây

URL_RE = re.compile(r"https?://\S+", re.I)
TIKTOK_HOSTS = ("tiktok.com", "vm.tiktok", "vt.tiktok", "douyin.com")
FACEBOOK_HOSTS = ("facebook.com", "fb.watch", "fb.com", "fb.gg")
INSTA_HOSTS = ("instagram.com", "instagr.am")
THREADS_HOSTS = ("threads.net", "threads.com")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")

COUNTRY_NAMES = {
    "VN": "Viet Nam", "US": "United States", "JP": "Japan", "KR": "South Korea",
    "CN": "China", "TW": "Taiwan", "HK": "Hong Kong", "TH": "Thailand",
    "ID": "Indonesia", "MY": "Malaysia", "SG": "Singapore", "PH": "Philippines",
    "GB": "United Kingdom", "FR": "France", "DE": "Germany", "RU": "Russia",
    "AU": "Australia", "CA": "Canada", "BR": "Brazil", "IN": "India",
}

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("tiktokdown")

URL_CACHE: dict[str, str] = {}
USER_LANG: dict[int, str] = {}  # Lưu ngôn ngữ theo user_id: 'vi' hoặc 'en'
# Lưu danh sách theo dõi: {chat_id: {username: {"count": int, "nickname": str}}}
FOLLOW_TRACK: dict[int, dict[str, dict]] = {}

# --------------------------------------------------------------- ngôn ngữ ----
TEXTS = {
    "vi": {
        "help": (
            "🎬 *TikTokDown*\n"
            "Gửi link *TikTok / Facebook / Reels / Instagram / Threads* để chọn tải:\n"
            "• 🎬 Video không watermark\n"
            "• 🖼 Ảnh / Album ảnh\n"
            "• 🎵 Nhạc MP3 (hỗ trợ mọi nền tảng)\n\n"
            "*Danh sách lệnh:*\n"
            "/start — Chọn ngôn ngữ & mở menu chính\n"
            "/help — Xem hướng dẫn\n"
            "/audio `<link>` — Tải nhanh nhạc MP3\n"
            "/follow `<@username>` — Theo dõi follow TikTok realtime\n"
            "/unfollow `<@username>` — Dừng theo dõi\n"
            "/following — Xem danh sách đang theo dõi\n\n"
            f"📦 Giới hạn file: {MAX_MB}MB (giới hạn Telegram)."
        ),
        "btn_help": "📖 Hướng dẫn",
        "btn_lang": "🌐 Đổi ngôn ngữ",
        "btn_photos": "Photos (Ảnh)",
        "btn_video": "Video",
        "btn_gallery": "VideoGallery ({n} ảnh + nhạc)",
        "btn_audio": "Audio (MP3)",
        "choose_variant": "Chọn định dạng muốn tải:",
        "checking": "⏳ Đang kiểm tra nội dung...",
        "processing": "⏳ Đang xử lý ({mode})...",
        "extracting_audio": "🎵 Đang tách nhạc MP3...",
        "sending_video": "📤 Đang gửi video...",
        "sending_video_multi": "📤 Đang gửi video ({i}/{total})...",
        "sending_images": "📤 Đang gửi {n} ảnh...",
        "unsupported": "❌ Link không thuộc TikTok / Facebook / Reels / Instagram / Threads.",
        "expired": "⚠️ Link đã hết hạn, bạn gửi lại link giúp mình nhé.",
        "audio_usage": "Cú pháp: `/audio <link>`",
        "no_video_audio": "Không tìm thấy video để tách nhạc.",
        "no_image_tiktok": "Link này là video, không phải bài đăng ảnh.",
        "no_video_tiktok": "Không tìm thấy video nào.",
        "no_image": "Không tìm thấy ảnh nào trong link này.",
        "no_video": "Không tìm thấy video nào trong link này.",
        "no_media": "Không tải được nội dung nào.",
        "failed": "❌ Thất bại: {e}",
        "lang_saved": "✅ Đã chuyển sang Tiếng Việt!",
    },
    "en": {
        "help": (
            "🎬 *TikTokDown*\n"
            "Send a *TikTok / Facebook / Reels / Instagram / Threads* link to download:\n"
            "• 🎬 Video without watermark\n"
            "• 🖼 Photos / Photo Album\n"
            "• 🎵 Audio MP3 (all platforms supported)\n\n"
            "*Commands:*\n"
            "/start — Choose language & main menu\n"
            "/help — Show instructions\n"
            "/audio `<link>` — Quick download MP3 audio\n"
            "/follow `<@username>` — Track TikTok followers realtime\n"
            "/unfollow `<@username>` — Stop tracking\n"
            "/following — Show tracked list\n\n"
            f"📦 File size limit: {MAX_MB}MB (Telegram limit)."
        ),
        "btn_help": "📖 Instructions",
        "btn_lang": "🌐 Change language",
        "btn_photos": "Photos",
        "btn_video": "Video",
        "btn_gallery": "VideoGallery ({n} photos + audio)",
        "btn_audio": "Audio (MP3)",
        "choose_variant": "Choose download variant:",
        "checking": "⏳ Checking media...",
        "processing": "⏳ Processing ({mode})...",
        "extracting_audio": "🎵 Extracting MP3 audio...",
        "sending_video": "📤 Sending video...",
        "sending_video_multi": "📤 Sending video ({i}/{total})...",
        "sending_images": "📤 Sending {n} photos...",
        "unsupported": "❌ Unsupported link. Please send TikTok / Facebook / Reels / Instagram / Threads.",
        "expired": "⚠️ Link expired, please send the link again.",
        "audio_usage": "Usage: `/audio <link>`",
        "no_video_audio": "No video found to extract audio.",
        "no_image_tiktok": "This link is a video, not a photo post.",
        "no_video_tiktok": "No video found.",
        "no_image": "No photos found in this link.",
        "no_video": "No videos found in this link.",
        "no_media": "No media could be downloaded.",
        "failed": "❌ Failed: {e}",
        "lang_saved": "✅ Language set to English!",
    },
}


def get_lang(user_id: int | None) -> str:
    if user_id and user_id in USER_LANG:
        return USER_LANG[user_id]
    return "vi"


def t(user_id: int | None, key: str, **kwargs) -> str:
    lang = get_lang(user_id)
    text = TEXTS.get(lang, TEXTS["vi"]).get(key, key)
    return text.format(**kwargs) if kwargs else text


def language_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🇻🇳 Tiếng Việt", callback_data="lang:vi"),
            InlineKeyboardButton("🇺🇸 English", callback_data="lang:en"),
        ]
    ])


# -------------------------------------------- Web Server cho Render & Uptime --
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"TikTokDown is running!")

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()

    def log_message(self, format, *args):
        return


def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    log.info("Health server đang lắng nghe ở port %s", port)
    server.serve_forever()


# --------------------------------------------------------------- tiện ích -----
def is_admin(update: Update) -> bool:
    user = update.effective_user
    return bool(user and user.id == OWNER_ID)


def detect_platform(url: str) -> str | None:
    low = url.lower()
    for h in TIKTOK_HOSTS:
        if h in low:
            return "tiktok"
    for h in FACEBOOK_HOSTS:
        if h in low:
            return "facebook"
    for h in INSTA_HOSTS:
        if h in low:
            return "instagram"
    for h in THREADS_HOSTS:
        if h in low:
            return "threads"
    return None


def clean_instagram_url(url: str) -> str:
    """Loại bỏ tham số rác (?igsh=..., ?utm_source=...) và chuẩn hóa /reels/ -> /reel/."""
    if any(h in url.lower() for h in INSTA_HOSTS):
        base = url.split("?", 1)[0].split("#", 1)[0]
        base = base.replace("/reels/", "/reel/")
        return base
    return url


def cache_url(url: str) -> str:
    uid = uuid.uuid4().hex[:10]
    if len(URL_CACHE) > 500:
        URL_CACHE.clear()
    URL_CACHE[uid] = url
    return uid


def format_uptime(seconds: float) -> str:
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h:
        parts.append(f"{h}h")
    if m:
        parts.append(f"{m}m")
    parts.append(f"{s}s")
    return " ".join(parts)


def country_name(code: str) -> str:
    if not code:
        return "Unknown"
    c = code.upper()
    return COUNTRY_NAMES.get(c, c)


def make_source_caption(url: str, bot_username: str = "", extra: str = "") -> str:
    safe_url = html.escape(url, quote=True)
    via_url = f"https://t.me/{bot_username}" if bot_username else safe_url
    src_line = f'<a href="{safe_url}">Source</a> ❖ <a href="{via_url}">Via</a>'
    if extra:
        safe_extra = html.escape(extra)
        return f"{safe_extra}\n\n{src_line}"
    return src_line


async def send_tiktok_info_reply(reply_to_msg, info: dict):
    """Reply giống TikArchive: blockquote (@user + caption) và Country: ..."""
    if not reply_to_msg:
        return
    username = f"@{html.escape(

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
    username = f"@{html.escape(info['author_id'])}" if info.get("author_id") else ""
    title = html.escape(info.get("title") or "")
    quote_lines = [line for line in (username, title) if line]
    if quote_lines:
        body = f"<blockquote>{chr(10).join(quote_lines)}</blockquote>\n"
    else:
        body = ""
    c_name = html.escape(country_name(info.get("region", "")))
    text = f"{body}Country: {c_name}"
    await reply_to_msg.reply_text(
        text=text,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


async def update_status(msg, text: str, reply_markup=None):
    if msg.photo:
        await msg.edit_caption(caption=text, reply_markup=reply_markup)
    else:
        await msg.edit_text(text=text, reply_markup=reply_markup)


# ----------------------------------------- Theo dõi Follower TikTok realtime --
def fetch_tiktok_user_info(username: str) -> dict:
    """Lấy thông tin user TikTok (số follow, nickname) qua tikwm user/info API."""
    clean_user = username.lstrip("@").strip()
    r = requests.get(
        "https://www.tikwm.com/api/user/info",
        params={"unique_id": clean_user},
        timeout=20,
        proxies={"http": PROXY, "https": PROXY} if PROXY else None,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        },
    )
    r.raise_for_status()
    data = r.json()
    if data.get("code") != 0 or not data.get("data"):
        raise RuntimeError(data.get("msg") or "Không tìm thấy user TikTok này.")
    stats = data["data"].get("stats") or {}
    user_obj = data["data"].get("user") or {}
    return {
        "unique_id": user_obj.get("uniqueId") or clean_user,
        "nickname": user_obj.get("nickname") or clean_user,
        "followers": int(stats.get("followerCount") or 0),
        "likes": int(stats.get("heartCount") or 0),
    }


async def follow_monitor_loop(app: Application):
    """Vòng lặp chạy nền kiểm tra tăng/giảm follower theo thời gian thực."""
    while True:
        await asyncio.sleep(CHECK_INTERVAL)
        if not FOLLOW_TRACK:
            continue

        all_users = {u for users in FOLLOW_TRACK.values() for u in users.keys()}
        latest_stats: dict[str, dict] = {}
        for uname in all_users:
            try:
                latest_stats[uname] = await asyncio.to_thread(fetch_tiktok_user_info, uname)
            except Exception as e:
                log.warning("follow check fail @%s: %s", uname, e)

        for chat_id, users_map in list(FOLLOW_TRACK.items()):
            for uname, info in list(users_map.items()):
                new_data = latest_stats.get(uname)
                if not new_data:
                    continue
                old_count = info["count"]
                new_count = new_data["followers"]
                diff = new_count - old_count
                if diff != 0:
                    users_map[uname]["count"] = new_count
                    users_map[uname]["nickname"] = new_data["nickname"]
                    arrow = "📈 +" if diff > 0 else "📉 "
                    text = (
                        f"🔔 *Cập nhật Follower*\n"
                        f"• User: *{new_data['nickname']}* (`@{uname}`)\n"
                        f"• Thay đổi: `{arrow}{diff:,}`\n"
                        f"• Hiện tại: `{new_count:,}` (trước: `{old_count:,}`)"
                    )
                    try:
                        await app.bot.send_message(
                            chat_id=chat_id,
                            text=text,
                            parse_mode="Markdown",
                        )
                    except Exception as e:
                        log.warning("Gửi thông báo follow lỗi cho %s: %s", chat_id, e)


# ------------------------------------------------------- TikTok qua tikwm ----
def tiktok_via_tikwm(url: str) -> dict:
    r = requests.get(
        TIKTOK_API,
        params={"url": url, "hd": 1},
        timeout=30,
        proxies={"http": PROXY, "https": PROXY} if PROXY else None,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        },
    )
    r.raise_for_status()
    data = r.json()
    if data.get("code") != 0 or not data.get("data"):
        raise RuntimeError(f"tikwm: {data.get('msg', 'unknown error')}")
    d = data["data"]
    author_obj = d.get("author") if isinstance(d.get("author"), dict) else {}
    author_name = author_obj.get("nickname", "")
    author_id = author_obj.get("unique_id", "")

    return {
        "video": d.get("hdplay") or d.get("play") or d.get("wmplay"),
        "music": d.get("music"),
        "images": d.get("images") or [],
        "title": (d.get("title") or "")[:900],
        "author": author_name,
        "author_id": author_id,
        "region": (d.get("region") or "").upper(),
    }


def download_to(path: str, url: str):
    proxies = {"http": PROXY, "https": PROXY} if PROXY else None
    ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    header_sets = [
        {"User-Agent": ua, "Referer": "https://www.tiktok.com/"},
        {"User-Agent": ua},
    ]
    last_err = None
    for headers in header_sets:
        try:
            with requests.get(
                url,
                stream=True,
                timeout=60,
                proxies=proxies,
                headers=headers,
            ) as r:
                r.raise_for_status()
                with open(path, "wb") as f:
                    for chunk in r.iter_content(1 << 16):
                        f.write(chunk)
                return
        except requests.HTTPError as e:
            last_err = e
            continue
    if last_err:
        raise last_err


# ------------------------------------ FB / Reels / IG / Threads qua Cobalt ---
def download_via_cobalt(url: str, outdir: str) -> list[str]:
    url = clean_instagram_url(url)
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    }
    payload = {
        "url": url,
        "videoQuality": "1080",
        "filenameStyle": "basic",
    }
    r = requests.post(
        COBALT_API,
        json=payload,
        headers=headers,
        timeout=20,
        proxies={"http": PROXY, "https": PROXY} if PROXY else None,
    )
    r.raise_for_status()
    data = r.json()

    status = data.get("status")
    files = []
    if status in ("tunnel", "redirect") and data.get("url"):
        dl_url = data["url"]
        ext = ".jpg" if any(e in dl_url.lower() for e in (".jpg", ".jpeg", ".png", ".webp")) else ".mp4"
        path = os.path.join(outdir, f"cobalt_media{ext}")
        download_to(path, dl_url)
        files.append(path)
    elif status == "picker" and data.get("picker"):
        for idx, item in enumerate(data["picker"][:20]):
            item_url = item.get("url")
            if not item_url:
                continue
            ext = ".jpg" if item.get("type") == "photo" else ".mp4"
            path = os.path.join(outdir, f"cobalt_{idx:02d}{ext}")
            download_to(path, item_url)
            files.append(path)
    else:
        raise RuntimeError(f"cobalt: {data.get('error', {}).get('code', 'unknown error')}")
    return files


# ----------------------------------------------------- fallback qua yt-dlp ---
def download_with_ytdlp(url: str, outdir: str, playlist: bool = False) -> list[str]:
    url = clean_instagram_url(url)
    out_tpl = os.path.join(outdir, "%(id).60s_%(autonumber)02d.%(ext)s")
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "-f", "best[ext=mp4]/bv*[ext=mp4]+ba[ext=m4a]/best",
        "--no-warnings",
        "--ignore-errors",
        "--max-filesize", f"{MAX_MB}M",
        "--merge-output-format", "mp4",
        "--user-agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "-o", out_tpl,
    ]
    cmd += ["--yes-playlist"] if playlist else ["--no-playlist"]
    if COOKIES and os.path.isfile(COOKIES):
        cmd += ["--cookies", COOKIES]
    if PROXY:
        cmd += ["--proxy", PROXY]
    cmd.append(url)

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    files = sorted(
        glob.glob(os.path.join(outdir, "*")),
        key=os.path.getmtime,
    )
    if not files:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = err[-1] if err else "unknown error"
        raise RuntimeError(f"yt-dlp: {tail[:300]}")
    return files


# ---------------------------------------------- Audio extractor (ffmpeg) -----
def extract_mp3_from_video(video_path: str, out_dir: str) -> str:
    mp3_path = os.path.join(out_dir, "audio.mp3")
    cmd = [
        "ffmpeg", "-y", "-i", video_path,
        "-vn", "-acodec", "libmp3lame", "-q:a", "4",
        mp3_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode or not os.path.isfile(mp3_path):
        raise RuntimeError("Could not extract MP3 audio from this video.")
    return mp3_path


# -------------------------------------------------------------- gửi Telegram --
def split_files(paths: list[str]) -> tuple[list[str], list[str]]:
    imgs = [p for p in paths if p.lower().endswith(IMG_EXT)]
    vids = [p for p in paths if p not in imgs]
    return imgs, vids


async def send_album(message, images: list[str], caption: str):
    last_msg = None
    for i in range(0, len(images), 10):
        group = images[i:i + 10]
        media = []
        opened = []
        try:
            for j, p in enumerate(group):
                f = open(p, "rb")
                opened.append(f)
                media.append(
                    InputMediaPhoto(
                        f,
                        caption=caption[:1024] if (i == 0 and j == 0) else None,
                        parse_mode="HTML" if (i == 0 and j == 0) else None,
                    )
                )
            msgs = await message.reply_media_group(
                media=media, read_timeout=120, write_timeout=120, connect_timeout=60
            )
            if last_msg is None and msgs:
                last_msg = msgs[0]
        finally:
            for f in opened:
                f.close()
    return last_msg


async def send_video(message, path: str, caption: str):
    size = os.path.getsize(path)
    if size > MAX_MB * 1024 * 1024:
        raise RuntimeError(f"File too large ({size // (1024 * 1024)}MB > {MAX_MB}MB)")
    with open(path, "rb") as f:
        return await message.reply_video(
            video=f,
            caption=caption[:1024],
            parse_mode="HTML",
            supports_streaming=True,
            read_timeout=120,
            write_timeout=120,
            connect_timeout=60,
        )


# ----------------------------------------------------------------- xử lý tải --
async def process_media(message, url: str, mode: str, status_msg, bot_username: str = "", user_id: int | None = None):
    platform = detect_platform(url)
    if not platform:
        await update_status(status_msg, t(user_id, "unsupported"))
        return

    tmp = tempfile.mkdtemp(prefix="td_")
    try:
        cap_src = make_source_caption(url, bot_username)

        # ---- Chế độ Audio (MP3) ----
        if mode == "audio":
            await update_status(status_msg, t(user_id, "extracting_audio"))
            if platform == "tiktok":
                info = tiktok_via_tikwm(url)
                if info.get("music"):
                    path = os.path.join(tmp, "audio.mp3")
                    download_to(path, info["music"])
                    with open(path, "rb") as f:
                        sent = await message.reply_audio(
                            audio=f,
                            title=f"{info['author'] or 'tiktok'}_audio.mp3",
                            caption=cap_src,
                            parse_mode="HTML",
                        )
                    await send_tiktok_info_reply(sent, info)
                    await status_msg.delete()
                    return

            try:
                files = download_via_cobalt(url, tmp)
            except Exception as e:
                log.warning("cobalt fail (%s), fallback yt-dlp", e)
                files = download_with_ytdlp(url, tmp)
            _, vids = split_files(files)
            if not vids:
                raise RuntimeError(t(user_id, "no_video_audio"))
            mp3 = extract_mp3_from_video(vids[0], tmp)
            with open(mp3, "rb") as f:
                await message.reply_audio(
                    audio=f,
                    title=f"{platform}_audio.mp3",
                    caption=cap_src,
                    parse_mode="HTML",
                )
            await status_msg.delete()
            return

        # ---- Chế độ Video / Ảnh / VideoGallery cho TikTok ----
        if platform == "tiktok":
            try:
                info = tiktok_via_tikwm(url)

                if mode == "image":
                    if not info["images"]:
                        raise RuntimeError(t(user_id, "no_image_tiktok"))
                    await update_status(status_msg, t(user_id, "sending_images", n=len(info["images"])))
                    paths = []
                    for idx, iu in enumerate(info["images"][:30]):
                        p = os.path.join(tmp, f"img_{idx:02d}.jpg")
                        download_to(p, iu)
                        paths.append(p)
                    sent = await send_album(message, paths, cap_src)
                    await send_tiktok_info_reply(sent, info)
                    await status_msg.delete()
                    return

                if mode == "auto" and info["images"]:
                    await update_status(status_msg, t(user_id, "sending_images", n=len(info["images"])))
                    paths = []
                    for idx, iu in enumerate(info["images"][:30]):
                        p = os.path.join(tmp, f"img_{idx:02d}.jpg")
                        download_to(p, iu)
                        paths.append(p)
                    sent = await send_album(message, paths, cap_src)
                    await send_tiktok_info_reply(sent, info)
                    if info.get("music"):
                        mp3 = os.path.join(tmp, "audio.mp3")
                        download_to(mp3, info["music"])
                        with open(mp3, "rb") as f:
                            await message.reply_audio(
                                audio=f, title="tiktok_audio.mp3", caption=cap_src, parse_mode="HTML",
                            )
                    await status_msg.delete()
                    return

                if not info.get("video"):
                    raise RuntimeError(t(user_id, "no_video_tiktok"))
                path = os.path.join(tmp, "tiktok.mp4")
                download_to(path, info["video"])
                await update_status(status_msg, t(user_id, "sending_video"))
                sent = await send_video(message, path, cap_src)
                await send_tiktok_info_reply(sent, info)
                await status_msg.delete()
                return

            except Exception as e:
                if mode == "image":
                    raise
                log.warning("tikwm fail (%s), fallback yt-dlp", e)
                files = download_with_ytdlp(url, tmp)
                imgs, vids = split_files(files)
                if imgs and mode in ("auto", "image"):
                    await send_album(message, imgs, cap_src)
                if vids and mode in ("auto", "video"):
                    await update_status(status_msg, t(user_id, "sending_video"))
                    await send_video(message, vids[0], cap_src)
                await status_msg.delete()
                return

        # ---- Facebook / Reels / Instagram / Threads ----
        try:
            files = download_via_cobalt(url, tmp)
        except Exception as e:
            log.warning("cobalt fail (%s), fallback yt-dlp", e)
            files = download_with_ytdlp(url, tmp, playlist=True)

        imgs, vids = split_files(files)

        if mode == "image":
            if not imgs:
                raise RuntimeError(t(user_id, "no_image"))
            await send_album(message, imgs, cap_src)
            await status_msg.delete()
            return

        if mode == "video":
            if not vids:
                raise RuntimeError(t(user_id, "no_video"))
            total = len(vids[:3])
            for i, path in enumerate(vids[:3], 1):
                await update_status(status_msg, t(user_id, "sending_video_multi", i=i, total=total))
                await send_video(message, path, cap_src)
            await status_msg.delete()
            return

        if imgs:
            await send_album(message, imgs, cap_src)
        total = len(vids[:3])
        for i, path in enumerate(vids[:3], 1):
            await update_status(status_msg, t(user_id, "sending_video_multi", i=i, total=total))
            await send_video(message, path, cap_src)
        if not imgs and not vids:
            raise RuntimeError(t(user_id, "no_media"))
        await status_msg.delete()

    except Exception as e:
        log.exception("tải lỗi: %s", url)
        await update_status(status_msg, t(user_id, "failed", e=e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------- handlers --
async def cmd_start(update: Update, _: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "🌐 Vui lòng chọn ngôn ngữ / Please choose your language:",
        reply_markup=language_keyboard(),
    )


async def cmd_help(update: Update, _: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id if update.effective_user else None
    kb = [
        [InlineKeyboardButton(t(uid, "btn_lang"), callback_data="sys:lang")],
    ]
    await update.effective_message.reply_text(
        t(uid, "help"),
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def cmd_status(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    up = format_uptime(time.time() - START_TIME)
    has_cookies = "✅ Đã cấu hình" if (COOKIES and os.path.isfile(COOKIES)) else "❌ Chưa có"
    has_proxy = "✅ Đã cấu hình" if PROXY else "❌ Không dùng"
    has_loading = "✅ Có" if os.path.isfile(LOADING_IMG) else "❌ Chưa upload"
    total_tracked = sum(len(v) for v in FOLLOW_TRACK.values())
    text = (
        "📊 *Trạng thái TikTokDown (Admin)*\n"
        f"• Uptime: `{up}`\n"
        f"• Giới hạn file: `{MAX_MB} MB`\n"
        f"• Ảnh chờ (`loading.JPG`): {has_loading}\n"
        f"• Cookies (IG/FB): {has_cookies}\n"
        f"• Proxy: {has_proxy}\n"
        f"• Cobalt API: `{COBALT_API}`\n"
        f"• Link đang nhớ: `{len(URL_CACHE)}`\n"
        f"• User đã chọn ngôn ngữ: `{len(USER_LANG)}`\n"
        f"• Tài khoản đang theo dõi follow: `{total_tracked}`"
    )
    await update.effective_message.reply_text(text, parse_mode="Markdown")


async def cmd_audio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id if update.effective_user else None
    if not ctx.args:
        await update.effective_message.reply_text(t(uid, "audio_usage"), parse_mode="Markdown")
        return
    msg = await update.effective_message.reply_text(t(uid, "processing", mode="audio"))
    await process_media(update.effective_message, ctx.args[0], "audio", msg, ctx.bot.username, uid)


async def cmd_follow(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not ctx.args:
        await update.effective_message.reply_text(
            "Cú pháp: `/follow <@username>`\nVí dụ: `/follow @tiktok`",
            parse_mode="Markdown",
        )
        return

    username = ctx.args[0].lstrip("@").strip().lower()
    msg = await update.effective_message.reply_text(f"⏳ Đang lấy dữ liệu `@{username}`...", parse_mode="Markdown")
    try:
        info = await asyncio.to_thread(fetch_tiktok_user_info, username)
        real_user = info["unique_id"].lower()
        FOLLOW_TRACK.setdefault(chat_id, {})[real_user] = {
            "count": info["followers"],
            "nickname": info["nickname"],
        }
        await msg.edit_text(
            f"✅ *Đang theo dõi theo thời gian thực!*\n"
            f"• User: *{info['nickname']}* (`@{info['unique_id']}`)\n"
            f"• Follower hiện tại: `{info['followers']:,}`\n"
            f"• Tổng tim: `{info['likes']:,}`\n\n"
            f"Bot sẽ tự báo ngay khi số follow tăng/giảm (kiểm tra mỗi {CHECK_INTERVAL}s).\n"
            f"Dừng theo dõi: `/unfollow @{info['unique_id']}`",
            parse_mode="Markdown",
        )
    except Exception as e:
        await msg.edit_text(f"❌ Không theo dõi được `@{username}`: {e}", parse_mode="Markdown")


async def cmd_unfollow(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if not ctx.args:
        await update.effective_message.reply_text("Cú pháp: `/unfollow <@username>`", parse_mode="Markdown")
        return
    username = ctx.args[0].lstrip("@").strip().lower()
    users_map = FOLLOW_TRACK.get(chat_id, {})
    if username in users_map:
        del users_map[username]
        await update.effective_message.reply_text(f"🗑 Đã dừng theo dõi `@{username}`.", parse_mode="Markdown")
    else:
        await update.effective_message.reply_text(f"⚠️ Bạn chưa theo dõi `@{username}`.", parse_mode="Markdown")


async def cmd_following(update: Update, _: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    users_map = FOLLOW_TRACK.get(chat_id, {})
    if not users_map:
        await update.effective_message.reply_text(
            "📭 Bạn chưa theo dõi user TikTok nào.\nDùng `/follow <@username>` để bắt đầu!",
            parse_mode="Markdown",
        )
        return
    lines = ["📋 *Danh sách đang theo dõi:*"]
    for uname, info in users_map.items():
        lines.append(f"• *{info['nickname']}* (`@{uname}`): `{info['count']:,}` follow")
    await update.effective_message.reply_text("\n".join(lines), parse_mode="Markdown")


async def handle_link(update: Update, _: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id if update.effective_user else None
    text = update.effective_message.text or ""
    urls = URL_RE.findall(text)
    if not urls:
        return
    url = urls[0]
    platform = detect_platform(url)
    if not platform:
        return

    uid = cache_url(url)

    if os.path.isfile(LOADING_IMG):
        with open(LOADING_IMG, "rb") as f:
            status = await update.effective_message.reply_photo(
                photo=f,
                caption=t(user_id, "checking"),
                reply_to_message_id=update.effective_message.message_id,
            )
    else:
        status = await update.effective_message.reply_text(
            t(user_id, "checking"),
            reply_to_message_id=update.effective_message.message_id,
        )

    img_count = 0
    has_video = True

    if platform == "tiktok":
        try:
            info = tiktok_via_tikwm(url)
            img_count = len(info.get("images") or [])
            has_video = bool(info.get("video"))
        except Exception as e:
            log.warning("Không lấy trước được thông tin TikTok: %s", e)

    kb = []
    if platform == "tiktok":
        if img_count > 0:
            kb.append([InlineKeyboardButton(t(user_id, "btn_gallery", n=img_count), callback_data=f"dl:auto:{uid}")])
            kb.append([InlineKeyboardButton(t(user_id, "btn_photos"), callback_data=f"dl:image:{uid}")])
        elif has_video:
            kb.append([InlineKeyboardButton(t(user_id, "btn_video"), callback_data=f"dl:video:{uid}")])
    else:
        kb.append([InlineKeyboardButton(t(user_id, "btn_video"), callback_data=f"dl:video:{uid}")])
        kb.append([InlineKeyboardButton(t(user_id, "btn_photos"), callback_data=f"dl:image:{uid}")])

    kb.append([InlineKeyboardButton(t(user_id, "btn_audio"), callback_data=f"dl:audio:{uid}")])

    await update_status(status, t(user_id, "choose_variant"), reply_markup=InlineKeyboardMarkup(kb))


async def handle_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id = query.from_user.id if query.from_user else None
    data = query.data or ""

    if data.startswith("lang:"):
        lang_code = data.split(":", 1)[1]
        if lang_code in ("vi", "en") and user_id:
            USER_LANG[user_id] = lang_code
        await query.answer(t(user_id, "lang_saved"))
        kb = [
            [InlineKeyboardButton(t(user_id, "btn_help"), callback_data="sys:help")],
            [InlineKeyboardButton(t(user_id, "btn_lang"), callback_data="sys:lang")],
        ]
        await query.message.edit_text(
            t(user_id, "help"),
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(kb),
        )
        return

    await query.answer()

    if data == "sys:lang":
        await query.message.edit_text(
            "🌐 Vui lòng chọn ngôn ngữ / Please choose your language:",
            reply_markup=language_keyboard(),
        )
        return

    if data == "sys:help":
        await query.message.reply_text(t(user_id, "help"), parse_mode="Markdown")
        return

    if data.startswith("dl:"):
        parts = data.split(":", 2)
        if len(parts) != 3:
            return
        _, mode, uid = parts
        url = URL_CACHE.get(uid)
        if not url:
            await update_status(query.message, t(user_id, "expired"))
            return
        await update_status(query.message, t(user_id, "processing", mode=mode))
        await query.message.chat.send_action(ChatAction.TYPING)
        await process_media(query.message, url, mode, query.message, ctx.bot.username, user_id)


async def on_error(update, context):
    log.error("Lỗi không bắt được: %s", context.error)


# --------------------------------------------------------------------- main --
def main():
    if not TOKEN:
        print("Thiếu token! Chạy: BOT_TOKEN=xxx python bot.py")
        sys.exit(1)

    threading.Thread(target=run_health_server, daemon=True).start()

    async def post_init(application: Application):
        asyncio.create_task(follow_monitor_loop(application))

    app = Application.builder().token(TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("audio", cmd_audio))
    app.add_handler(CommandHandler("follow", cmd_follow))
    app.add_handler(CommandHandler("unfollow", cmd_unfollow))
    app.add_handler(CommandHandler("following", cmd_following))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    app.add_error_handler(on_error)

    log.info("TikTokDown đã chạy. Ctrl+C để dừng.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

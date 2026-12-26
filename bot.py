#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MediaGrab Bot — Tải video/ảnh/nhạc/Live Photo TikTok / Instagram / Threads vào Telegram.
Đã tích hợp sẵn HTTP Health Server (GET + HEAD) cho Render & UptimeRobot.
"""
import os
import re
import sys
import glob
import time
import uuid
import shutil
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
TOKEN = os.getenv("8980505537:AAFWlusBjhxLV8Uuu52zPb69BwcLzajZ7sQ") or (sys.argv[1] if len(sys.argv) > 1 else "")
MAX_MB = 49
TIKTOK_API = "https://www.tikwm.com/api/"
PROXY = os.getenv("PROXY")
COOKIES = os.getenv("IG_COOKIES")
LIVE_SECS = 3
START_TIME = time.time()

URL_RE = re.compile(r"https?://\S+", re.I)
TIKTOK_HOSTS = ("tiktok.com", "vm.tiktok", "vt.tiktok", "douyin.com")
INSTA_HOSTS = ("instagram.com", "instagr.am")
THREADS_HOSTS = ("threads.net", "threads.com")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("mediagrab")

# Lưu tạm URL theo ID ngắn để tránh giới hạn 64 bytes của callback_data Telegram
URL_CACHE: dict[str, str] = {}


# -------------------------------------------- Web Server cho Render & Uptime --
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"Bot is running!")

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


# ------------------------------------------------------------ phát hiện URL ---
def detect_platform(url: str) -> str | None:
    low = url.lower()
    for h in TIKTOK_HOSTS:
        if h in low:
            return "tiktok"
    for h in INSTA_HOSTS:
        if h in low:
            return "instagram"
    for h in THREADS_HOSTS:
        if h in low:
            return "threads"
    return None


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


# ------------------------------------------------------- TikTok qua tikwm ----
def tiktok_via_tikwm(url: str) -> dict:
    r = requests.get(
        TIKTOK_API,
        params={"url": url, "hd": 1},
        timeout=30,
        proxies={"http": PROXY, "https": PROXY} if PROXY else None,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    r.raise_for_status()
    data = r.json()
    if data.get("code") != 0 or not data.get("data"):
        raise RuntimeError(f"tikwm: {data.get('msg', 'không rõ lỗi')}")
    d = data["data"]
    author = d.get("author", {}).get("nickname", "") if isinstance(d.get("author"), dict) else ""
    return {
        "video": d.get("hdplay") or d.get("play") or d.get("wmplay"),
        "music": d.get("music"),
        "images": d.get("images") or [],
        "title": (d.get("title") or "TikTok")[:900],
        "author": author,
    }


def download_to(path: str, url: str):
    with requests.get(
        url,
        stream=True,
        timeout=60,
        proxies={"http": PROXY, "https": PROXY} if PROXY else None,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.tikwm.com/"},
    ) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)


# ------------------------------------------------- Instagram/Threads qua ytdlp
def download_with_ytdlp(url: str, outdir: str, playlist: bool = False) -> list[str]:
    out_tpl = os.path.join(outdir, "%(id).60s_%(n).3s.%(ext)s")
    cmd = [
        sys.executable, "-m", "yt_dlp",
        "-f", "mp4/bv*+ba/b",
        "--no-warnings",
        "--max-filesize", f"{MAX_MB}M",
        "--merge-output-format", "mp4",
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
        reverse=True,
    )
    if not files:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = err[-1] if err else "không rõ lỗi"
        raise RuntimeError(f"yt-dlp: {tail[:300]}")
    return files


# --------------------------------------------------------- Live Photo maker --
def make_live_photo(video_path: str, out_dir: str) -> str:
    mov = os.path.join(out_dir, "IMG_live.MOV")
    cmd = [
        "ffmpeg", "-y",
        "-t", str(LIVE_SECS), "-i", video_path,
        "-an", "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
        "-movflags", "use_metadata_tags+faststart",
        "-metadata", f"com.apple.quicktime.content.identifier={uuid.uuid4().hex.upper()}",
        "-metadata", "com.apple.quicktime.still-image-time=0",
        mov,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode or not os.path.isfile(mov):
        tail = (proc.stderr or "").strip().splitlines()
        raise RuntimeError(f"ffmpeg: {tail[-1][:200] if tail else 'không rõ lỗi'}")
    return mov


# -------------------------------------------------------------- gửi Telegram --
def split_files(paths: list[str]) -> tuple[list[str], list[str]]:
    imgs = [p for p in paths if p.lower().endswith(IMG_EXT)]
    vids = [p for p in paths if p not in imgs]
    return imgs, vids


async def send_album(message, images: list[str], caption: str):
    for i in range(0, len(images), 10):
        group = images[i:i + 10]
        media = []
        opened = []
        try:
            for j, p in enumerate(group):
                f = open(p, "rb")
                opened.append(f)
                media.append(InputMediaPhoto(f, caption=caption[:1024] if j == 0 else None))
            await message.reply_media_group(
                media=media, read_timeout=120, write_timeout=120, connect_timeout=60
            )
        finally:
            for f in opened:
                f.close()


async def send_video(message, path: str, caption: str):
    size = os.path.getsize(path)
    if size > MAX_MB * 1024 * 1024:
        raise RuntimeError(f"File quá lớn ({size // (1024 * 1024)}MB > {MAX_MB}MB)")
    with open(path, "rb") as f:
        await message.reply_video(
            video=f,
            caption=caption[:1024],
            supports_streaming=True,
            read_timeout=120,
            write_timeout=120,
            connect_timeout=60,
        )


# ----------------------------------------------------------------- xử lý tải --
async def process_media(message, url: str, mode: str, status_msg):
    """
    mode: 'auto' | 'video' | 'image' | 'audio' | 'live'
    """
    platform = detect_platform(url)
    if not platform:
        await status_msg.edit_text("❌ Link không thuộc TikTok / Instagram / Threads.")
        return

    tmp = tempfile.mkdtemp(prefix="mg_")
    try:
        # ---- Chế độ Audio ----
        if mode == "audio":
            if platform != "tiktok":
                raise RuntimeError("Hiện chỉ hỗ trợ tách nhạc MP3 từ link TikTok.")
            await status_msg.edit_text("🎵 Đang tách nhạc MP3...")
            info = tiktok_via_tikwm(url)
            if not info.get("music"):
                raise RuntimeError("Bài này không có nhạc gốc.")
            path = os.path.join(tmp, "audio.mp3")
            download_to(path, info["music"])
            with open(path, "rb") as f:
                await message.reply_audio(audio=f, title=f"{info['author'] or 'tiktok'}_audio.mp3")
            await status_msg.delete()
            return

        # ---- Chế độ Live Photo ----
        if mode == "live":
            await status_msg.edit_text("📸 Đang tạo Live Photo...")
            if platform == "tiktok":
                info = tiktok_via_tikwm(url)
                if not info.get("video"):
                    raise RuntimeError("Bài này không có video để làm Live Photo.")
                vid = os.path.join(tmp, "v.mp4")
                download_to(vid, info["video"])
                img = None
                if info.get("images"):
                    img = os.path.join(tmp, "still.jpg")
                    download_to(img, info["images"][0])
            else:
                files = download_with_ytdlp(url, tmp)
                imgs, vids = split_files(files)
                if not vids:
                    raise RuntimeError("Chỉ thấy ảnh, không có video.")
                vid = vids[0]
                img = imgs[0] if imgs else None

            if img is None:
                img = os.path.join(tmp, "still.jpg")
                proc = subprocess.run(
                    ["ffmpeg", "-y", "-i", vid, "-vframes", "1", "-q:v", "2", img],
                    capture_output=True, text=True, timeout=60,
                )
                if proc.returncode or not os.path.isfile(img):
                    raise RuntimeError("Không tạo được ảnh tĩnh từ video.")

            mov = make_live_photo(vid, tmp)
            await status_msg.edit_text("📤 Đang gửi ảnh + file MOV...")
            with open(img, "rb") as f:
                await message.reply_photo(
                    photo=f,
                    caption="🖼 Ảnh tĩnh của Live Photo",
                    read_timeout=120, write_timeout=120, connect_timeout=60,
                )
            with open(mov, "rb") as f:
                await message.reply_document(
                    document=f, filename="IMG_live.MOV",
                    caption=(
                        "📱 *Cách ghép Live Photo:*\n"
                        "1. Lưu ảnh trên + file MOV về Thư viện\n"
                        "2. Mở app *Live Photo Importer* hoặc Filza\n"
                        "3. Chọn ảnh + MOV → *Save as Live Photo*"
                    ),
                    parse_mode="Markdown",
                    read_timeout=120, write_timeout=120, connect_timeout=60,
                )
            await status_msg.delete()
            return

        # ---- Chế độ Video / Ảnh / Tất cả (auto) ----
        if platform == "tiktok":
            try:
                info = tiktok_via_tikwm(url)
                cap = f"🛰 {info['author']}\n{info['title']}"

                if mode == "image":
                    if not info["images"]:
                        raise RuntimeError("Link này là video, không phải bài đăng ảnh.")
                    await status_msg.edit_text(f"📤 Đang gửi {len(info['images'])} ảnh...")
                    paths = []
                    for idx, iu in enumerate(info["images"][:30]):
                        p = os.path.join(tmp, f"img_{idx:02d}.jpg")
                        download_to(p, iu)
                        paths.append(p)
                    await send_album(message, paths, cap)
                    await status_msg.delete()
                    return

                if mode == "auto" and info["images"]:
                    await status_msg.edit_text(f"📤 Đang gửi {len(info['images'])} ảnh...")
                    paths = []
                    for idx, iu in enumerate(info["images"][:30]):
                        p = os.path.join(tmp, f"img_{idx:02d}.jpg")
                        download_to(p, iu)
                        paths.append(p)
                    await send_album(message, paths, cap)
                    if info.get("music"):
                        mp3 = os.path.join(tmp, "audio.mp3")
                        download_to(mp3, info["music"])
                        with open(mp3, "rb") as f:
                            await message.reply_audio(audio=f, title="tiktok_audio.mp3")
                    await status_msg.delete()
                    return

                if not info.get("video"):
                    raise RuntimeError("Không tìm thấy video nào.")
                path = os.path.join(tmp, "tiktok.mp4")
                download_to(path, info["video"])
                await status_msg.edit_text("📤 Đang gửi video...")
                await send_video(message, path, cap)
                await status_msg.delete()
                return

            except Exception as e:
                if mode == "image":
                    raise
                log.warning("tikwm fail (%s), fallback yt-dlp", e)
                files = download_with_ytdlp(url, tmp)
                imgs, vids = split_files(files)
                if imgs and mode in ("auto", "image"):
                    await send_album(message, imgs, "🛰 TikTok")
                if vids and mode in ("auto", "video"):
                    await status_msg.edit_text("📤 Đang gửi video...")
                    await send_video(message, vids[0], "🛰 TikTok (via yt-dlp)")
                await status_msg.delete()
                return

        # Instagram / Threads
        files = download_with_ytdlp(url, tmp, playlist=True)
        imgs, vids = split_files(files)
        label = "Instagram" if platform == "instagram" else "Threads"

        if mode == "image":
            if not imgs:
                raise RuntimeError("Không tìm thấy ảnh nào trong link này.")
            await send_album(message, imgs, f"🛰 {label}")
            await status_msg.delete()
            return

        if mode == "video":
            if not vids:
                raise RuntimeError("Không tìm thấy video nào trong link này.")
            for i, path in enumerate(vids[:3], 1):
                await status_msg.edit_text(f"📤 Đang gửi video ({i}/{len(vids[:3])})...")
                await send_video(message, path, f"🛰 {label}")
            await status_msg.delete()
            return

        if imgs:
            await send_album(message, imgs, f"🛰 {label}")
        for i, path in enumerate(vids[:3], 1):
            await status_msg.edit_text(f"📤 Đang gửi video ({i}/{len(vids[:3])})...")
            await send_video(message, path, f"🛰 {label}")
        if not imgs and not vids:
            raise RuntimeError("Không tải được nội dung nào.")
        await status_msg.delete()

    except Exception as e:
        log.exception("tải lỗi: %s", url)
        await status_msg.edit_text(f"❌ Thất bại: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------- handlers --
HELP_TEXT = (
    "🎬 *MediaGrab Bot*\n"
    "Gửi link **TikTok / Instagram / Threads** để chọn tải:\n"
    "• 🎬 Video không watermark\n"
    "• 🖼 Ảnh / Album ảnh\n"
    "• 🎵 Nhạc MP3 (TikTok)\n"
    "• 📸 Live Photo (ảnh + MOV)\n\n"
    "*Danh sách lệnh:*\n"
    "/start — Mở menu chính\n"
    "/help — Xem hướng dẫn\n"
    "/ping — Kiểm tra bot & độ trễ\n"
    "/status — Xem trạng thái hệ thống\n"
    "/audio `<link>` — Tải nhanh nhạc MP3 (TikTok)\n"
    "/live `<link>` — Làm nhanh Live Photo\n\n"
    f"📦 Giới hạn file: {MAX_MB}MB (giới hạn Telegram)."
)


async def cmd_start(update: Update, _: ContextTypes.DEFAULT_TYPE):
    kb = [
        [InlineKeyboardButton("🏓 Ping Bot", callback_data="sys:ping")],
        [InlineKeyboardButton("ℹ️ Trạng thái", callback_data="sys:status")],
        [InlineKeyboardButton("📖 Hướng dẫn", callback_data="sys:help")],
    ]
    await update.effective_message.reply_text(
        HELP_TEXT,
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def cmd_ping(update: Update, _: ContextTypes.DEFAULT_TYPE):
    t0 = time.perf_counter()
    msg = await update.effective_message.reply_text("🏓 Đang đo...")
    ms = int((time.perf_counter() - t0) * 1000)
    up = format_uptime(time.time() - START_TIME)
    await msg.edit_text(
        f"🟢 *Pong!* Bot đang hoạt động bình thường.\n⏱ Độ trễ: `{ms} ms`\n⏳ Uptime: `{up}`",
        parse_mode="Markdown",
    )


async def cmd_status(update: Update, _: ContextTypes.DEFAULT_TYPE):
    up = format_uptime(time.time() - START_TIME)
    has_cookies = "✅ Đã cấu hình" if (COOKIES and os.path.isfile(COOKIES)) else "❌ Chưa có"
    has_proxy = "✅ Đã cấu hình" if PROXY else "❌ Không dùng"
    text = (
        "📊 *Trạng thái MediaGrab Bot*\n"
        f"• Uptime: `{up}`\n"
        f"• Giới hạn file: `{MAX_MB} MB`\n"
        f"• IG Cookies: {has_cookies}\n"
        f"• Proxy: {has_proxy}\n"
        f"• Link đang nhớ: `{len(URL_CACHE)}`"
    )
    await update.effective_message.reply_text(text, parse_mode="Markdown")


async def cmd_audio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await update.effective_message.reply_text("Cú pháp: `/audio <link TikTok>`", parse_mode="Markdown")
        return
    msg = await update.effective_message.reply_text("⏳ Đang xử lý...")
    await process_media(update.effective_message, ctx.args[0], "audio", msg)


async def cmd_live(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await update.effective_message.reply_text("Cú pháp: `/live <link TikTok/Instagram>`", parse_mode="Markdown")
        return
    msg = await update.effective_message.reply_text("⏳ Đang xử lý...")
    await process_media(update.effective_message, ctx.args[0], "live", msg)


async def handle_link(update: Update, _: ContextTypes.DEFAULT_TYPE):
    text = update.effective_message.text or ""
    urls = URL_RE.findall(text)
    if not urls:
        return
    url = urls[0]
    platform = detect_platform(url)
    if not platform:
        return

    uid = cache_url(url)
    status = await update.effective_message.reply_text(
        "⏳ Đang kiểm tra nội dung...",
        reply_to_message_id=update.effective_message.message_id,
    )

    img_count = 0
    has_video = True
    has_music = False

    if platform == "tiktok":
        try:
            info = tiktok_via_tikwm(url)
            img_count = len(info.get("images") or [])
            has_video = bool(info.get("video"))
            has_music = bool(info.get("music"))
        except Exception as e:
            log.warning("Không lấy trước được thông tin TikTok: %s", e)

    # Xếp nút dọc full-width giống giao diện TikArchive
    kb = []
    if img_count > 0:
        kb.append([InlineKeyboardButton(f"VideoGallery ({img_count})", callback_data=f"dl:auto:{uid}")])
        kb.append([InlineKeyboardButton("Photos", callback_data=f"dl:image:{uid}")])
    elif has_video:
        kb.append([InlineKeyboardButton("Video", callback_data=f"dl:video:{uid}")])

    if has_music or platform == "tiktok":
        kb.append([InlineKeyboardButton("Audio (MP3)", callback_data=f"dl:audio:{uid}")])

    kb.append([InlineKeyboardButton("Live Photo", callback_data=f"dl:live:{uid}")])

    await status.edit_text(
        "Choose download variant",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def handle_callback(update: Update, _: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "sys:ping":
        up = format_uptime(time.time() - START_TIME)
        await query.message.reply_text(f"🟢 *Pong!* Bot vẫn đang chạy tốt.\n⏳ Uptime: `{up}`", parse_mode="Markdown")
        return
    if data == "sys:status":
        up = format_uptime(time.time() - START_TIME)
        await query.message.reply_text(f"📊 *Trạng thái:* Live\n⏳ Uptime: `{up}`\n📦 Max file: `{MAX_MB} MB`", parse_mode="Markdown")
        return
    if data == "sys:help":
        await query.message.reply_text(HELP_TEXT, parse_mode="Markdown")
        return

    if data.startswith("dl:"):
        parts = data.split(":", 2)
        if len(parts) != 3:
            return
        _, mode, uid = parts
        url = URL_CACHE.get(uid)
        if not url:
            await query.edit_message_text("⚠️ Link đã hết hạn, bạn gửi lại link giúp mình nhé.")
            return
        await query.edit_message_text(f"⏳ Đang xử lý ({mode})...")
        await query.message.chat.send_action(ChatAction.TYPING)
        await process_media(query.message, url, mode, query.message)


async def on_error(update, context):
    log.error("Lỗi không bắt được: %s", context.error)


# --------------------------------------------------------------------- main --
def main():
    if not TOKEN:
        print("Thiếu token! Chạy: BOT_TOKEN=xxx python bot.py")
        sys.exit(1)

    # Chạy HTTP server ở luồng phụ cho Render & UptimeRobot
    threading.Thread(target=run_health_server, daemon=True).start()

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("ping", cmd_ping))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("audio", cmd_audio))
    app.add_handler(CommandHandler("live", cmd_live))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    app.add_error_handler(on_error)

    log.info("MediaGrab bot đã chạy. Ctrl+C để dừng.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

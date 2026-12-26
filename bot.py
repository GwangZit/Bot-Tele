#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MediaGrab Bot — Tải video/ảnh/Live Photo TikTok / Instagram / Threads vào Telegram.

Chạy:
    pip install -r requirements.txt
    export BOT_TOKEN="8980505537:AAFWlusBjhxLV8Uuu52zPb69BwcLzajZ7sQ"   (hoặc: python bot.py <token>)
    python bot.py

Tùy chọn:
    export IG_COOKIES=/đường/dẫn/cookies.txt   (cần nếu tải Instagram stories/private)
    export PROXY=http://user:pass@host:port    (mạng bị chặn thì dùng)
"""
import os
import re
import sys
import glob
import uuid
import shutil
import logging
import tempfile
import subprocess 
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Bot is running!")
    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-type", "text/plain")
        self.end_headers()

    def log_message(self, format, *args):
        return
        
def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    server.serve_forever()

threading.Thread(target=run_health_server, daemon=True).start()


import requests
from telegram import Update
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import (Application, CommandHandler, ContextTypes,
                          MessageHandler, filters)

# ---------------------------------------------------------------- cấu hình ---
TOKEN = os.getenv("BOT_TOKEN") or (sys.argv[1] if len(sys.argv) > 1 else "")
MAX_MB = 49                      # Telegram bot API gửi file tối đa 50MB
TIKTOK_API = "https://www.tikwm.com/api/"
PROXY = os.getenv("PROXY")
COOKIES = os.getenv("IG_COOKIES")
LIVE_SECS = 3                    # độ dài video của Live Photo (giây)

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


# ------------------------------------------------------- TikTok qua tikwm ----
def tiktok_via_tikwm(url: str) -> dict:
    """API public, trả link no-watermark + nhạc + ảnh (photo post)."""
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
        "images": d.get("images") or [],     # photo post / slideshow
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
    """Tải về, trả danh sách file (playlist/carousel -> nhiều file)."""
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
def make_live_photo(image_path: str, video_path: str, out_dir: str) -> str:
    """Tạo MOV Live Photo (không đóng ảnh vào zip — ảnh gửi riêng bằng photo)."""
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


async def send_album(update: Update, images: list[str], caption: str):
    """Gửi album ảnh (tối đa 10 ảnh/lần, chia nhóm)."""
    from telegram import InputMediaPhoto
    for i in range(0, len(images), 10):
        group = images[i:i + 10]
        media = []
        for j, p in enumerate(group):
            with open(p, "rb") as f:
                media.append(InputMediaPhoto(f, caption=caption[:1024] if j == 0 else None))
        await update.effective_message.reply_media_group(
            media=media, read_timeout=120, write_timeout=120, connect_timeout=60)


async def send_video(update: Update, path: str, caption: str):
    size = os.path.getsize(path)
    if size > MAX_MB * 1024 * 1024:
        raise RuntimeError(f"File quá lớn ({size // (1024*1024)}MB > {MAX_MB}MB — Telegram giới hạn bot 50MB)")
    with open(path, "rb") as f:
        await update.effective_message.reply_video(
            video=f,
            caption=caption[:1024],
            supports_streaming=True,
            read_timeout=120,
            write_timeout=120,
            connect_timeout=60,
        )


# ----------------------------------------------------------------- handlers --
HELP = (
    "🎬 *MediaGrab Bot*\n"
    "Gửi link là bot tải về liền:\n"
    "• TikTok (video không watermark / ảnh album)\n"
    "• Instagram (reels/post/carousel)\n"
    "• Threads\n\n"
    "Lệnh:\n"
    "/start — hướng dẫn\n"
    "/audio <link> — lấy nhạc TikTok (mp3)\n"
    "/live <link> — làm Live Photo: ảnh gửi riêng + file MOV",
    f"Giới hạn file: {MAX_MB}MB (do Telegram bot API).\n"
    "Link story/private Instagram cần cookies — liên hệ chủ bot."
)


async def cmd_start(update: Update, _: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(HELP, parse_mode="Markdown")


async def cmd_audio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await update.effective_message.reply_text("Cú pháp: /audio <link TikTok>")
        return
    url = ctx.args[0]
    msg = await update.effective_message.reply_text("🎵 Đang tách nhạc...")
    try:
        if detect_platform(url) != "tiktok":
            raise RuntimeError("Lệnh /audio chỉ hỗ trợ TikTok.")
        info = tiktok_via_tikwm(url)
        if not info.get("music"):
            raise RuntimeError("Bài này không có nhạc gốc.")
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "audio.mp3")
        download_to(path, info["music"])
        with open(path, "rb") as f:
            await update.effective_message.reply_audio(audio=f, title="tiktok_audio.mp3")
        shutil.rmtree(tmp, ignore_errors=True)
        await msg.delete()
    except Exception as e:
        await msg.edit_text(f"❌ Lỗi: {e}")


async def cmd_live(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Live Photo: ảnh tĩnh gửi như photo, MOV gửi như document (không zip)."""
    if not ctx.args:
        await update.effective_message.reply_text(
            "Cú pháp: /live <link TikTok/Instagram>\n"
            "Bot gửi ảnh (photo) + file MOV để ghép thành Live Photo."
        )
        return
    url = ctx.args[0]
    platform = detect_platform(url)
    if not platform:
        await update.effective_message.reply_text("❌ Link không thuộc TikTok/Instagram/Threads.")
        return
    msg = await update.effective_message.reply_text("📸 Đang làm Live Photo...")
    tmp = tempfile.mkdtemp(prefix="mg_live_")
    try:
        if platform == "tiktok":
            info = tiktok_via_tikwm(url)
            if not info.get("video"):
                raise RuntimeError("Bài này không có video để làm Live Photo.")
            vid = os.path.join(tmp, "v.mp4")
            download_to(vid, info["video"])
            img = None
            if info.get("images"):
                # Photo post: lấy ảnh gốc full-res thay vì bóc khung video
                img = os.path.join(tmp, "still.jpg")
                download_to(img, info["images"][0])
        else:
            files = download_with_ytdlp(url, tmp)
            imgs, vids = split_files(files)
            if not vids:
                raise RuntimeError("Chỉ thấy ảnh, không có video.")
            vid = vids[0]
            img = imgs[0] if imgs else os.path.join(tmp, "still.jpg")

        # Ảnh tĩnh: ảnh gốc album nếu có, không thì bóc khung đầu tiên của video
        if img is None:
            img = os.path.join(tmp, "still.jpg")
            proc = subprocess.run(
                ["ffmpeg", "-y", "-i", vid, "-vframes", "1", "-q:v", "2", img],
                capture_output=True, text=True, timeout=60)
            if proc.returncode or not os.path.isfile(img):
                raise RuntimeError("Không tạo được ảnh tĩnh từ video.")

        mov = make_live_photo(img, vid, tmp)
        await msg.edit_text("📤 Đang gửi ảnh + MOV...")
        with open(img, "rb") as f:
            await update.effective_message.reply_photo(
                photo=f,
                caption="🖼 Ảnh tĩnh của Live Photo",
                read_timeout=120, write_timeout=120, connect_timeout=60)
        with open(mov, "rb") as f:
            await update.effective_message.reply_document(
                document=f, filename="IMG_live.MOV",
                caption=(
                    "📱 *Ghép Live Photo:*\n"
                    "1. Lưu ảnh trên + file MOV này về Thư viện\n"
                    "2. Mở app *Live Photo Importer* (App Store) hoặc Filza\n"
                    "3. Chọn ảnh JPG + file MOV → *Save as Live Photo*"
                ),
                read_timeout=120, write_timeout=120, connect_timeout=60)
        shutil.rmtree(tmp, ignore_errors=True)
        await msg.delete()
    except Exception as e:
        await msg.edit_text(f"❌ Lỗi: {e}")


async def handle_link(update: Update, _: ContextTypes.DEFAULT_TYPE):
    text = update.effective_message.text or ""
    urls = URL_RE.findall(text)
    for url in urls:
        platform = detect_platform(url)
        if not platform:
            continue
        status = await update.effective_message.reply_text(
            f"⏳ Đang tải ({platform})..."
        )
        await update.effective_chat.send_action(ChatAction.TYPING)
        tmp = tempfile.mkdtemp(prefix="mg_")
        try:
            if platform == "tiktok":
                try:
                    info = tiktok_via_tikwm(url)
                    cap = f"🛰 {info['author']}\n{info['title']}"
                    if info["images"]:  # photo post / slideshow
                        await status.edit_text(f"📤 Đang gửi {len(info['images'])} ảnh...")
                        paths = []
                        for idx, iu in enumerate(info["images"][:30]):
                            p = os.path.join(tmp, f"img_{idx:02d}.jpg")
                            download_to(p, iu)
                            paths.append(p)
                        await send_album(update, paths, cap)
                        if info.get("music"):
                            mp3 = os.path.join(tmp, "audio.mp3")
                            download_to(mp3, info["music"])
                            with open(mp3, "rb") as f:
                                await update.effective_message.reply_audio(
                                    audio=f, title="tiktok_audio.mp3")
                        await status.delete()
                        return
                    if not info.get("video"):
                        raise RuntimeError("Không tìm thấy video/ảnh nào.")
                    path = os.path.join(tmp, "tiktok.mp4")
                    download_to(path, info["video"])
                except Exception as e:  # tikwm chết -> fallback yt-dlp
                    log.warning("tikwm fail (%s), fallback yt-dlp", e)
                    files = download_with_ytdlp(url, tmp)
                    imgs, vids = split_files(files)
                    if imgs:
                        await send_album(update, imgs, "🛰 TikTok")
                    if vids:
                        path = vids[0]
                        await status.edit_text("📤 Đang gửi file...")
                        await send_video(update, path, "🛰 TikTok (via yt-dlp)")
                    if imgs and not vids:
                        await status.delete()
                    return
                await status.edit_text("📤 Đang gửi file...")
                await send_video(update, path, cap)
            else:
                files = download_with_ytdlp(url, tmp, playlist=True)
                imgs, vids = split_files(files)
                if imgs:
                    await send_album(update, imgs, f"🛰 {'Instagram' if platform == 'instagram' else 'Threads'}")
                for path in vids[:3]:  # carousel nhiều video: gửi tối đa 3
                    await status.edit_text(f"📤 Đang gửi video ({vids.index(path)+1}/{len(vids)})...")
                    await send_video(update, path, f"🛰 {'Instagram' if platform == 'instagram' else 'Threads'}")
                if not imgs and not vids:
                    raise RuntimeError("Không tải được nội dung nào.")
                if not vids or len(vids) <= 1:
                    await status.delete()
        except Exception as e:
            log.exception("tải lỗi: %s", url)
            await status.edit_text(f"❌ Thất bại: {e}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        break  # 1 link / tin nhắn là đủ


async def on_error(update, context):
    log.error("Lỗi không bắt được: %s", context.error)


# --------------------------------------------------------------------- main --
def main():
    if not TOKEN:
        print("Thiếu token! Chạy: BOT_TOKEN=xxx python bot.py")
        sys.exit(1)
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("audio", cmd_audio))
    app.add_handler(CommandHandler("live", cmd_live))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    app.add_error_handler(on_error)
    log.info("MediaGrab bot đã chạy. Ctrl+C để dừng.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

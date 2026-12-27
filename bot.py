#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TikTokDown — Tải video/ảnh/nhạc/Live Photo TikTok / Facebook / Reels / Instagram / Threads.
Đã tích hợp sẵn:
- HTTP Health Server (GET + HEAD) cho Render & UptimeRobot
- Ảnh chờ loading.JPG + Menu nút bấm xếp dọc giống TikArchive
- Caption Source ❖ Via (bấm được)
- Cobalt API + fallback yt-dlp cho Facebook / Reels / Instagram / Threads
- Hỗ trợ lấy Live Photo gốc TikTok + gắn chung ContentIdentifier (iOS) cho JPG & MOV
- Gửi file ảnh tĩnh/MOV dạng Document (không nén) giữ nguyên metadata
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
LIVE_SECS = 3
LOADING_IMG = "loading.JPG"
START_TIME = time.time()

URL_RE = re.compile(r"https?://\S+", re.I)
TIKTOK_HOSTS = ("tiktok.com", "vm.tiktok", "vt.tiktok", "douyin.com")
FACEBOOK_HOSTS = ("facebook.com", "fb.watch", "fb.com", "fb.gg")
INSTA_HOSTS = ("instagram.com", "instagr.am")
THREADS_HOSTS = ("threads.net", "threads.com")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("tiktokdown")

URL_CACHE: dict[str, str] = {}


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


def make_source_caption(url: str, bot_username: str = "", extra: str = "") -> str:
    safe_url = html.escape(url, quote=True)
    via_url = f"https://t.me/{bot_username}" if bot_username else safe_url
    src_line = f'<a href="{safe_url}">Source</a> ❖ <a href="{via_url}">Via</a>'
    if extra:
        safe_extra = html.escape(extra)
        return f"{safe_extra}\n\n{src_line}"
    return src_line


async def update_status(msg, text: str, reply_markup=None):
    if msg.photo:
        await msg.edit_caption(caption=text, reply_markup=reply_markup)
    else:
        await msg.edit_text(text=text, reply_markup=reply_markup)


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
        raise RuntimeError(f"tikwm: {data.get('msg', 'không rõ lỗi')}")
    d = data["data"]
    author = d.get("author", {}).get("nickname", "") if isinstance(d.get("author"), dict) else ""

    images = d.get("images") or []
    live_items = d.get("live_images") if isinstance(d.get("live_images"), list) else []

    return {
        "video": d.get("hdplay") or d.get("play") or d.get("wmplay"),
        "music": d.get("music"),
        "images": images,
        "live_items": live_items,
        "title": (d.get("title") or "TikTok")[:900],
        "author": author,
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
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    }
    payload = {"url": url, "videoQuality": "720"}
    r = requests.post(
        COBALT_API,
        json=payload,
        headers=headers,
        timeout=30,
        proxies={"http": PROXY, "https": PROXY} if PROXY else None,
    )
    r.raise_for_status()
    data = r.json()

    status = data.get("status")
    files = []
    if status in ("tunnel", "redirect") and data.get("url"):
        path = os.path.join(outdir, "cobalt_media.mp4")
        download_to(path, data["url"])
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
        raise RuntimeError(f"cobalt: {data.get('error', {}).get('code', 'không rõ lỗi')}")
    return files


# ----------------------------------------------------- fallback qua yt-dlp ---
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
        raise RuntimeError("Không thể tách nhạc MP3 từ video này.")
    return mp3_path


# --------------------------------------------------------- Live Photo maker --
def tag_live_photo_pair(img_path: str, mov_src_path: str, out_dir: str, reencode: bool = False) -> tuple[str, str]:
    asset_id = str(uuid.uuid4()).upper()
    out_img = os.path.join(out_dir, "IMG_LIVE.JPG")
    out_mov = os.path.join(out_dir, "IMG_LIVE.MOV")

    if reencode:
        cmd_mov = [
            "ffmpeg", "-y",
            "-t", str(LIVE_SECS),
            "-i", mov_src_path,
            "-vf", "scale='min(720,iw)':-2:flags=lanczos,fps=30",
            "-an",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "26",
            "-threads", "1",
            "-pix_fmt", "yuv420p",
            "-movflags", "use_metadata_tags+faststart",
            "-metadata", f"com.apple.quicktime.content.identifier={asset_id}",
            "-metadata", "com.apple.quicktime.still-image-time=0",
            out_mov,
        ]
    else:
        cmd_mov = [
            "ffmpeg", "-y",
            "-i", mov_src_path,
            "-c", "copy",
            "-movflags", "use_metadata_tags+faststart",
            "-metadata", f"com.apple.quicktime.content.identifier={asset_id}",
            "-metadata", "com.apple.quicktime.still-image-time=0",
            out_mov,
        ]

    proc = subprocess.run(cmd_mov, capture_output=True, text=True, timeout=60)
    if proc.returncode or not os.path.isfile(out_mov):
        tail = (proc.stderr or "").strip().splitlines()
        raise RuntimeError(f"ffmpeg: {tail[-1][:200] if tail else 'không rõ lỗi'}")

    if shutil.which("exiftool"):
        p_ex = subprocess.run(
            ["exiftool", "-overwrite_original", f"-ContentIdentifier={asset_id}", "-o", out_img, img_path],
            capture_output=True, text=True, timeout=30,
        )
        if p_ex.returncode or not os.path.isfile(out_img):
            shutil.copy2(img_path, out_img)
    else:
        shutil.copy2(img_path, out_img)

    return out_img, out_mov


def extract_still_frame(video_path: str, out_dir: str) -> str:
    img = os.path.join(out_dir, "still.jpg")
    cmd = [
        "ffmpeg", "-y", "-ss", "0.5", "-i", video_path,
        "-vframes", "1", "-vf", "scale='min(1080,iw)':-2:flags=lanczos", "-q:v", "2", img,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if proc.returncode or not os.path.isfile(img):
        subprocess.run(
            ["ffmpeg", "-y", "-i", video_path, "-vframes", "1", "-q:v", "2", img],
            capture_output=True, text=True, timeout=30,
        )
    if not os.path.isfile(img):
        raise RuntimeError("Không tạo được ảnh tĩnh từ video.")
    return img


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
                media.append(
                    InputMediaPhoto(
                        f,
                        caption=caption[:1024] if (i == 0 and j == 0) else None,
                        parse_mode="HTML" if (i == 0 and j == 0) else None,
                    )
                )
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
            parse_mode="HTML",
            supports_streaming=True,
            read_timeout=120,
            write_timeout=120,
            connect_timeout=60,
        )


# ----------------------------------------------------------------- xử lý tải --
async def process_media(message, url: str, mode: str, status_msg, bot_username: str = ""):
    platform = detect_platform(url)
    if not platform:
        await update_status(status_msg, "❌ Link không thuộc TikTok / Facebook / Reels / Instagram / Threads.")
        return

    tmp = tempfile.mkdtemp(prefix="td_")
    try:
        cap_src = make_source_caption(url, bot_username)

        # ---- Chế độ Audio (MP3) ----
        if mode == "audio":
            await update_status(status_msg, "🎵 Đang tách nhạc MP3...")
            if platform == "tiktok":
                info = tiktok_via_tikwm(url)
                if info.get("music"):
                    path = os.path.join(tmp, "audio.mp3")
                    download_to(path, info["music"])
                    with open(path, "rb") as f:
                        await message.reply_audio(
                            audio=f,
                            title=f"{info['author'] or 'tiktok'}_audio.mp3",
                            caption=cap_src,
                            parse_mode="HTML",
                        )
                    await status_msg.delete()
                    return

            try:
                files = download_via_cobalt(url, tmp)
            except Exception as e:
                log.warning("cobalt fail (%s), fallback yt-dlp", e)
                files = download_with_ytdlp(url, tmp)
            _, vids = split_files(files)
            if not vids:
                raise RuntimeError("Không tìm thấy video để tách nhạc.")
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

        # ---- Chế độ Live Photo ----
        if mode == "live":
            await update_status(status_msg, "📸 Đang xử lý Live Photo chuẩn iOS...")
            if platform == "tiktok":
                info = tiktok_via_tikwm(url)

                if info.get("live_items"):
                    for idx, item in enumerate(info["live_items"][:10], 1):
                        img_u = item.get("image") if isinstance(item, dict) else None
                        vid_u = item.get("video") if isinstance(item, dict) else item
                        if not vid_u:
                            continue
                        raw_vid = os.path.join(tmp, f"raw_{idx}.mp4")
                        download_to(raw_vid, vid_u)
                        raw_img = os.path.join(tmp, f"raw_{idx}.jpg")
                        if img_u:
                            download_to(raw_img, img_u)
                        else:
                            raw_img = extract_still_frame(raw_vid, tmp)

                        out_img, out_mov = tag_live_photo_pair(raw_img, raw_vid, tmp, reencode=False)
                        with open(out_img, "rb") as fi:
                            await message.reply_document(
                                document=fi, filename=f"IMG_LIVE_{idx:02d}.JPG",
                                caption=f"🖼 Ảnh gốc Live #{idx} (không nén)\n\n{cap_src}",
                                parse_mode="HTML",
                            )
                        with open(out_mov, "rb") as fm:
                            await message.reply_document(
                                document=fm, filename=f"IMG_LIVE_{idx:02d}.MOV",
                                caption=f"🎬 Video gốc Live #{idx} (đã gắn UUID)\n\n{cap_src}",
                                parse_mode="HTML",
                            )
                    await status_msg.delete()
                    return

                if info.get("images") and info.get("video"):
                    raw_img = os.path.join(tmp, "raw_still.jpg")
                    download_to(raw_img, info["images"][0])
                    raw_vid = os.path.join(tmp, "raw_live.mp4")
                    download_to(raw_vid, info["video"])
                    out_img, out_mov = tag_live_photo_pair(raw_img, raw_vid, tmp, reencode=False)
                elif info.get("video"):
                    raw_vid = os.path.join(tmp, "raw_v.mp4")
                    download_to(raw_vid, info["video"])
                    raw_img = extract_still_frame(raw_vid, tmp)
                    out_img, out_mov = tag_live_photo_pair(raw_img, raw_vid, tmp, reencode=True)
                else:
                    raise RuntimeError("Bài này không có dữ liệu video/live photo.")
            else:
                try:
                    files = download_via_cobalt(url, tmp)
                except Exception as e:
                    log.warning("cobalt fail (%s), fallback yt-dlp", e)
                    files = download_with_ytdlp(url, tmp)
                imgs, vids = split_files(files)
                if not vids:
                    raise RuntimeError("Chỉ thấy ảnh tĩnh, không có video.")
                raw_img = imgs[0] if imgs else extract_still_frame(vids[0], tmp)
                out_img, out_mov = tag_live_photo_pair(raw_img, vids[0], tmp, reencode=True)

            await update_status(status_msg, "📤 Đang gửi cặp file Live Photo không nén...")
            with open(out_img, "rb") as f:
                await message.reply_document(
                    document=f, filename="IMG_LIVE.JPG",
                    caption=f"🖼 Ảnh tĩnh Live Photo (không nén giữ metadata)\n\n{cap_src}",
                    parse_mode="HTML", read_timeout=120, write_timeout=120, connect_timeout=60,
                )
            with open(out_mov, "rb") as f:
                await message.reply_document(
                    document=f, filename="IMG_LIVE.MOV",
                    caption=(
                        "📱 <b>Cách nhập thành Live Photo iPhone:</b>\n"
                        "1. Lưu cả 2 file (<b>IMG_LIVE.JPG</b> &amp; <b>IMG_LIVE.MOV</b>) về Tệp/Ảnh\n"
                        "2. Dùng app <i>intoLive</i> / <i>Live Photo Importer</i> hoặc Shortcuts\n"
                        "3. Chọn cặp file cùng tên để lưu thành Live Photo gốc\n\n"
                        f"{cap_src}"
                    ),
                    parse_mode="HTML", read_timeout=120, write_timeout=120, connect_timeout=60,
                )
            await status_msg.delete()
            return

        # ---- Chế độ Video / Ảnh / Tất cả (auto) cho TikTok ----
        if platform == "tiktok":
            try:
                info = tiktok_via_tikwm(url)
                if mode == "image":
                    if not info["images"]:
                        raise RuntimeError("Link này là video, không phải bài đăng ảnh.")
                    await update_status(status_msg, f"📤 Đang gửi {len(info['images'])} ảnh...")
                    paths = []
                    for idx, iu in enumerate(info["images"][:30]):
                        p = os.path.join(tmp, f"img_{idx:02d}.jpg")
                        download_to(p, iu)
                        paths.append(p)
                    await send_album(message, paths, cap_src)
                    await status_msg.delete()
                    return

                if mode == "auto" and info["images"]:
                    await update_status(status_msg, f"📤 Đang gửi {len(info['images'])} ảnh...")
                    paths = []
                    for idx, iu in enumerate(info["images"][:30]):
                        p = os.path.join(tmp, f"img_{idx:02d}.jpg")
                        download_to(p, iu)
                        paths.append(p)
                    await send_album(message, paths, cap_src)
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
                    raise RuntimeError("Không tìm thấy video nào.")
                path = os.path.join(tmp, "tiktok.mp4")
                download_to(path, info["video"])
                await update_status(status_msg, "📤 Đang gửi video...")
                await send_video(message, path, cap_src)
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
                    await update_status(status_msg, "📤 Đang gửi video...")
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
                raise RuntimeError("Không tìm thấy ảnh nào trong link này.")
            await send_album(message, imgs, cap_src)
            await status_msg.delete()
            return

        if mode == "video":
            if not vids:
                raise RuntimeError("Không tìm thấy video nào trong link này.")
            for i, path in enumerate(vids[:3], 1):
                await update_status(status_msg, f"📤 Đang gửi video ({i}/{len(vids[:3])})...")
                await send_video(message, path, cap_src)
            await status_msg.delete()
            return

        if imgs:
            await send_album(message, imgs, cap_src)
        for i, path in enumerate(vids[:3], 1):
            await update_status(status_msg, f"📤 Đang gửi video ({i}/{len(vids[:3])})...")
            await send_video(message, path, cap_src)
        if not imgs and not vids:
            raise RuntimeError("Không tải được nội dung nào.")
        await status_msg.delete()

    except Exception as e:
        log.exception("tải lỗi: %s", url)
        await update_status(status_msg, f"❌ Thất bại: {e}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ----------------------------------------------------------------- handlers --
HELP_TEXT = (
    "🎬 *TikTokDown*\n"
    "Gửi link *TikTok / Facebook / Reels / Instagram / Threads* để chọn tải:\n"
    "• 🎬 Video không watermark\n"
    "• 🖼 Ảnh / Album ảnh\n"
    "• 🎵 Nhạc MP3 (hỗ trợ mọi nền tảng)\n"
    "• 📸 Live Photo (ảnh + MOV không nén, gắn UUID)\n\n"
    "*Danh sách lệnh:*\n"
    "/start — Mở menu chính\n"
    "/help — Xem hướng dẫn\n"
    "/audio `<link>` — Tải nhanh nhạc MP3\n"
    "/live `<link>` — Tải Live Photo chuẩn iOS\n\n"
    f"📦 Giới hạn file: {MAX_MB}MB (giới hạn Telegram)."
)


async def cmd_start(update: Update, _: ContextTypes.DEFAULT_TYPE):
    kb = [
        [InlineKeyboardButton("📖 Hướng dẫn", callback_data="sys:help")],
    ]
    await update.effective_message.reply_text(
        HELP_TEXT, parse_mode="Markdown", reply_markup=InlineKeyboardMarkup(kb),
    )


async def cmd_status(update: Update, _: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update):
        return
    up = format_uptime(time.time() - START_TIME)
    has_cookies = "✅ Đã cấu hình" if (COOKIES and os.path.isfile(COOKIES)) else "❌ Chưa có"
    has_proxy = "✅ Đã cấu hình" if PROXY else "❌ Không dùng"
    has_loading = "✅ Có" if os.path.isfile(LOADING_IMG) else "❌ Chưa upload"
    has_exiftool = "✅ Có" if shutil.which("exiftool") else "❌ Chưa cài"
    text = (
        "📊 *Trạng thái TikTokDown (Admin)*\n"
        f"• Uptime: `{up}`\n"
        f"• Giới hạn file: `{MAX_MB} MB`\n"
        f"• Ảnh chờ (`loading.JPG`): {has_loading}\n"
        f"• ExifTool (Live Photo JPG): {has_exiftool}\n"
        f"• Cookies (IG/FB): {has_cookies}\n"
        f"• Proxy: {has_proxy}\n"
        f"• Cobalt API: `{COBALT_API}`\n"
        f"• Link đang nhớ: `{len(URL_CACHE)}`"
    )
    await update.effective_message.reply_text(text, parse_mode="Markdown")


async def cmd_audio(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await update.effective_message.reply_text("Cú pháp: `/audio <link>`", parse_mode="Markdown")
        return
    msg = await update.effective_message.reply_text("⏳ Đang xử lý...")
    await process_media(update.effective_message, ctx.args[0], "audio", msg, ctx.bot.username)


async def cmd_live(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await update.effective_message.reply_text("Cú pháp: `/live <link>`", parse_mode="Markdown")
        return
    msg = await update.effective_message.reply_text("⏳ Đang xử lý...")
    await process_media(update.effective_message, ctx.args[0], "live", msg, ctx.bot.username)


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

    if os.path.isfile(LOADING_IMG):
        with open(LOADING_IMG, "rb") as f:
            status = await update.effective_message.reply_photo(
                photo=f,
                caption="⏳ Đang kiểm tra nội dung...",
                reply_to_message_id=update.effective_message.message_id,
            )
    else:
        status = await update.effective_message.reply_text(
            "⏳ Đang kiểm tra nội dung...",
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
    if img_count > 0:
        kb.append([InlineKeyboardButton(f"VideoGallery ({img_count})", callback_data=f"dl:auto:{uid}")])
        kb.append([InlineKeyboardButton("Photos", callback_data=f"dl:image:{uid}")])
    elif has_video:
        kb.append([InlineKeyboardButton("Video", callback_data=f"dl:video:{uid}")])

    kb.append([InlineKeyboardButton("Audio (MP3)", callback_data=f"dl:audio:{uid}")])
    kb.append([InlineKeyboardButton("Live Photo (iOS)", callback_data=f"dl:live:{uid}")])

    await update_status(status, "Choose download variant", reply_markup=InlineKeyboardMarkup(kb))


async def handle_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""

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
            await update_status(query.message, "⚠️ Link đã hết hạn, bạn gửi lại link giúp mình nhé.")
            return
        await update_status(query.message, f"⏳ Đang xử lý ({mode})...")
        await query.message.chat.send_action(ChatAction.TYPING)
        await process_media(query.message, url, mode, query.message, ctx.bot.username)


async def on_error(update, context):
    log.error("Lỗi không bắt được: %s", context.error)


# --------------------------------------------------------------------- main --
def main():
    if not TOKEN:
        print("Thiếu token! Chạy: BOT_TOKEN=xxx python bot.py")
        sys.exit(1)

    threading.Thread(target=run_health_server, daemon=True).start()

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("audio", cmd_audio))
    app.add_handler(CommandHandler("live", cmd_live))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    app.add_error_handler(on_error)

    log.info("TikTokDown đã chạy. Ctrl+C để dừng.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

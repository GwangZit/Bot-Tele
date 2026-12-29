#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tt_follow_tracker.py — Theo dõi follower / following / tim của tài khoản TikTok
theo thời gian thực (polling), in delta tăng/giảm mỗi vòng, ghi log CSV.

Nguồn dữ liệu (tự động fallback):
  1) tikwm.com API      -> /api/user/info?unique_id=<user>
  2) TikTok web HTML    -> https://www.tiktok.com/@<user>?lang=en (JSON nhúng)

Cách dùng:
  python tt_follow_tracker.py @username
  python tt_follow_tracker.py @user1 @user2 -i 15 --csv follow.log.csv
  python tt_follow_tracker.py 6740000000000000000 -i 10
  # bắn cảnh báo về Telegram khi follow tăng/giảm:
  TG_BOT_TOKEN=123:abc TG_CHAT_ID=123456 python tt_follow_tracker.py @user -i 20
  python tt_follow_tracker.py @user -i 20 --tg-token 123:abc --tg-chat 123456 --min-alert 5
"""

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

TIKWM_HOSTS = [
    "https://www.tikwm.com/api/user/info?unique_id={}",
    "https://tikwm.com/api/user/info?unique_id={}",
]


class C:
    """Màu ANSI, tự tắt khi không phải TTY."""
    on = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
    G = "\033[92m" if on else ""
    R = "\033[91m" if on else ""
    Y = "\033[93m" if on else ""
    B = "\033[96m" if on else ""
    D = "\033[90m" if on else ""
    BOLD = "\033[1m" if on else ""
    X = "\033[0m" if on else ""


def http_get(url, timeout=12, retries=2):
    last = None
    for _ in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "application/json,text/html,*/*",
                "Accept-Language": "en-US,en;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.8)
    raise last if last else RuntimeError("http_get failed")


def to_int(x):
    try:
        return int(x)
    except Exception:  # noqa: BLE001
        return None


# ---------- nguồn 1: tikwm ----------
def fetch_tikwm(uid):
    for tpl in TIKWM_HOSTS:
        try:
            raw = http_get(tpl.format(urllib.parse.quote(uid, safe="")))
            j = json.loads(raw)
            if j.get("code") not in (0, None):
                continue
            d = j.get("data") or {}
            st = d.get("stats") or d
            fol = to_int(st.get("followerCount"))
            if fol is None:
                continue
            return {
                "source": "tikwm",
                "nickname": d.get("nickname") or "",
                "followers": fol,
                "following": to_int(st.get("followingCount")) or 0,
                "hearts": to_int(st.get("heartCount")) or 0,
                "videos": to_int(st.get("videoCount")) or 0,
                "verified": bool(d.get("verified")),
            }
        except Exception:  # noqa: BLE001
            continue
    return None


# ---------- nguồn 2: HTML profile ----------
RE_FOL = re.compile(r'"followerCount"\s*:\s*(\d+)')
RE_FNG = re.compile(r'"followingCount"\s*:\s*(\d+)')
RE_HRT = re.compile(r'"heartCount"\s*:\s*(\d+)')
RE_VID = re.compile(r'"videoCount"\s*:\s*(\d+)')
RE_NICK = re.compile(r'"nickname"\s*:\s*"([^"]*)"')


def fetch_html(uid):
    name = uid.lstrip("@")
    if name.isdigit():
        url = "https://www.tiktok.com/embed/@_/{}".format(name)
    else:
        url = "https://www.tiktok.com/@{}?lang=en".format(urllib.parse.quote(name, safe=""))
    try:
        html = http_get(url, timeout=15, retries=1)
    except Exception:  # noqa: BLE001
        return None
    m = RE_FOL.search(html)
    if not m:
        return None

    def grab(rx):
        mm = rx.search(html)
        return int(mm.group(1)) if mm else 0

    nm = RE_NICK.search(html)
    return {
        "source": "html",
        "nickname": nm.group(1) if nm else "",
        "followers": int(m.group(1)),
        "following": grab(RE_FNG),
        "hearts": grab(RE_HRT),
        "videos": grab(RE_VID),
        "verified": '"verified":true' in html,
    }


def fetch(uid):
    r = fetch_tikwm(uid)
    if r:
        return r
    return fetch_html(uid)


def fmt_delta(d):
    if not d:
        return " 0"
    if d > 0:
        return "{}+{}{}".format(C.G, d, C.X)
    return "{}{}{}".format(C.R, d, C.X)


def fmt_k(n):
    if n is None:
        return "?"
    if n >= 1_000_000:
        return "{:.2f}M".format(n / 1_000_000)
    if n >= 1_000:
        return "{:.1f}K".format(n / 1000)
    return str(n)


def beep():
    try:
        sys.stdout.write("\a")
        sys.stdout.flush()
    except Exception:  # noqa: BLE001
        pass


# ---------- Telegram alert ----------
def tg_send(token, chat_id, text, timeout=10):
    """Gửi tin nhắn Telegram qua Bot API (urllib, không cần thư viện ngoài)."""
    url = "https://api.telegram.org/bot{}/sendMessage".format(token)
    data = urllib.parse.urlencode({
        "chat_id": str(chat_id),
        "text": text,
        "disable_web_page_preview": "true",
    }).encode()
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=data, headers={
                "User-Agent": UA,
                "Content-Type": "application/x-www-form-urlencoded",
            })
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode("utf-8", "replace")
            try:
                return bool(json.loads(body).get("ok"))
            except Exception:  # noqa: BLE001
                return True
        except Exception:  # noqa: BLE001
            time.sleep(1.5 * (attempt + 1))
    return False


def fmt_num(n):
    """3029 -> 3.029 (dấu chấm ngăn nghìn)."""
    try:
        return "{:,}".format(int(n)).replace(",", ".")
    except Exception:  # noqa: BLE001
        return str(n)


def tg_alert_text(user, prev, cur, total):
    d = cur - prev
    if d > 0:
        head = "vừa TĂNG +{} follow".format(fmt_num(d))
    else:
        head = "vừa GIẢM -{} follow".format(fmt_num(-d))
    return "@{} {} ({} → {}) | Tổng: {}{} ({})".format(
        user.lstrip("@"), head, fmt_num(prev), fmt_num(cur),
        "+" if total >= 0 else "-", fmt_num(abs(total)),
        datetime.now().strftime("%H:%M"))


def main():
    ap = argparse.ArgumentParser(
        description="Theo dõi follower TikTok theo thời gian thực")
    ap.add_argument("users", nargs="+", help="username (@abc) hoặc numeric user id")
    ap.add_argument("-i", "--interval", type=float, default=15.0,
                    help="giây giữa 2 lần poll (mặc định 15, tối thiểu 3)")
    ap.add_argument("--csv", default="follow_tracker.csv", help="file log CSV")
    ap.add_argument("--once", action="store_true", help="poll 1 lần rồi thoát")
    ap.add_argument("--beep", action="store_true", help="kêu tiếng khi có thay đổi")
    ap.add_argument("--max-errors", type=int, default=12,
                    help="cảnh báo sau N lỗi liên tiếp (mặc định 12)")
    ap.add_argument("--tg-token",
                    default=os.environ.get("TG_BOT_TOKEN") or os.environ.get("TT_TG_TOKEN"),
                    help="Bot token Telegram (hoặc env TG_BOT_TOKEN)")
    ap.add_argument("--tg-chat",
                    default=os.environ.get("TG_CHAT_ID") or os.environ.get("TT_TG_CHAT"),
                    help="Chat id Telegram (hoặc env TG_CHAT_ID)")
    ap.add_argument("--min-alert", type=int, default=1,
                    help="chỉ bắn Telegram khi |delta| >= N (mặc định 1)")
    ap.add_argument("--drop-guard", type=int, default=50,
                    help="bỏ qua số liệu rác khi follow rơi quá N%% (0 = tắt)")
    args = ap.parse_args()

    tg_on = bool(args.tg_token and args.tg_chat)
    if tg_on:
        ok = tg_send(args.tg_token, args.tg_chat,
                     "🟢 TT Follow Tracker khởi động — theo dõi: " + ", ".join(users))
        print("{}Telegram alert: {}{}".format(
            C.Y,
            "BẬT (đã gửi tin thử)" if ok else "BẬT nhưng gửi thử THẤT BẠI — kiểm tra token/chat",
            C.X))
    elif args.tg_token or args.tg_chat:
        print("{}Telegram alert: thiếu token hoặc chat id -> TẮT{}".format(C.Y, C.X))

    users = [u.strip() for u in args.users if u.strip()]
    interval = max(3.0, args.interval)

    state = {u: {"prev": None, "first": None, "t0": time.time(), "errors": 0}
             for u in users}

    new_csv = not os.path.exists(args.csv) or os.path.getsize(args.csv) == 0
    fh = open(args.csv, "a", newline="", encoding="utf-8")
    w = csv.writer(fh)
    if new_csv:
        w.writerow(["ts", "user", "followers", "delta", "following",
                    "hearts", "videos", "source", "nickname"])
        fh.flush()

    print("{}TT Follow Tracker{} — {} tài khoản, poll mỗi {}s, log: {}".format(
        C.BOLD, C.X, len(users), interval, args.csv))
    print("{}{}{}".format(C.D, "-" * 78, C.X))

    try:
        while True:
            ts = datetime.now().strftime("%H:%M:%S")
            for u in users:
                st = state[u]
                try:
                    d = fetch(u)
                except Exception:  # noqa: BLE001
                    d = None

                if not d:
                    st["errors"] += 1
                    print("[{}] {} {}{:<22}{} ❌ không lấy được dữ liệu ({}/{})".format(
                        ts, C.R, C.BOLD, u, C.X, st["errors"], args.max_errors))
                    continue

                st["errors"] = 0
                cur = d["followers"]
                prev = st["prev"]
                # bỏ số liệu rác: follow rơi về 0 hoặc giảm quá --drop-guard %
                if prev and args.drop_guard > 0 and (
                        cur == 0 or (prev - cur) * 100.0 / max(prev, 1) > args.drop_guard):
                    print("[{}] {:<22} ⚠️  số liệu bất thường {} → {} — bỏ qua vòng này".format(
                        ts, u, fmt_k(prev), fmt_k(cur)))
                    continue
                if st["first"] is None:
                    st["first"] = cur
                delta = 0 if prev is None else cur - prev

                if prev is None:
                    print("[{}] {:<22} 👤 follow {} | đang follow {} | ❤ {} 🎬 {} {}[{}]{}".format(
                        ts, u, C.BOLD + fmt_k(cur) + C.X, fmt_k(d["following"]),
                        fmt_k(d["hearts"]), d["videos"], C.D, d["source"], C.X))
                else:
                    total = cur - st["first"]
                    elapsed = max(time.time() - st["t0"], 1e-6)
                    if delta != 0:
                        if args.beep:
                            beep()
                        print("[{}] {:<22} 👤 {} → {}{}  {}Σ {:+d}{} | ⏱ {:.0f}s {}({:+.2f}/phút){}  {}{}".format(
                            ts, u, fmt_k(prev), C.BOLD + fmt_k(cur) + C.X,
                            fmt_delta(delta), C.D, total, C.X, elapsed,
                            C.D, delta * 60.0 / elapsed, C.X,
                            C.Y, "🔔" if args.beep else "", C.X))
                        if tg_on and abs(delta) >= args.min_alert:
                            tg_send(args.tg_token, args.tg_chat,
                                    tg_alert_text(u, prev, cur, total))
                    else:
                        print("[{}] {:<22} 👤 {}  không đổi  {}Σ {:+d}{}".format(
                            ts, u, fmt_k(cur), C.D, total, C.X))

                st["prev"] = cur
                w.writerow([datetime.now().isoformat(timespec="seconds"), u, cur,
                            delta, d["following"], d["hearts"], d["videos"],
                            d["source"], d["nickname"]])
                fh.flush()

            if args.once:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n{}Dừng theo dõi. Log đã lưu: {}{}".format(C.Y, args.csv, C.X))
    finally:
        fh.close()


if __name__ == "__main__":
    main()

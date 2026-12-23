#!/usr/bin/env python3
"""Extract video metadata and stream URLs with yt-dlp for the static parser site."""

import argparse
import datetime
import json
import os
import re
import sys
import traceback

import yt_dlp

TASK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RESULTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "results")


def human_size(num):
    if not isinstance(num, (int, float)) or num <= 0:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024.0:
            return f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} PB"


def friendly_error(exc):
    text = str(exc)
    lower = text.lower()
    if "sign in to confirm" in lower or "bot" in lower or "captcha" in lower:
        return "目标平台要求登录验证，请在仓库 Actions Secrets 中配置 YTDLP_COOKIES 后重试。"
    if "unsupported url" in lower:
        return "不支持该链接，或链接格式有误。请检查是否为有效的视频页面地址。"
    if "video unavailable" in lower or "private video" in lower:
        return "视频不存在、已删除或为私有视频，无法解析。"
    if "403" in text or "forbidden" in lower:
        return "目标平台拒绝了访问（403），可能是地区限制或风控，可稍后重试或配置 Cookies。"
    if "timed out" in lower or "timeout" in lower:
        return "连接目标平台超时，请稍后重试。"
    return text[:600] or "解析失败，未知错误。"


def normalize_format(f):
    url = f.get("url")
    if not url:
        return None
    vcodec_raw = f.get("vcodec")
    acodec_raw = f.get("acodec")
    size = f.get("filesize") or f.get("filesize_approx")
    has_video = (vcodec_raw != "none") if vcodec_raw is not None else bool(f.get("height") or f.get("width") or f.get("fps"))
    has_audio = (acodec_raw != "none") if acodec_raw is not None else (vcodec_raw == "none")
    return {
        "format_id": str(f.get("format_id") or ""),
        "ext": f.get("ext") or "",
        "format_note": f.get("format_note") or "",
        "height": f.get("height"),
        "width": f.get("width"),
        "fps": f.get("fps"),
        "vcodec": vcodec_raw or "unknown",
        "acodec": acodec_raw or "unknown",
        "tbr": round(f["tbr"], 1) if isinstance(f.get("tbr"), (int, float)) else None,
        "filesize": size,
        "filesize_human": human_size(size),
        "protocol": f.get("protocol") or "",
        "has_video": has_video,
        "has_audio": has_audio,
        "url": url,
        "http_headers": f.get("http_headers") or {},
    }


def pick_best(formats, predicate):
    candidates = [f for f in formats if predicate(f)]
    if not candidates:
        return None
    def score(f):
        return (
            (f.get("height") or 0),
            (f.get("tbr") or 0),
            (f.get("filesize") or 0),
            1 if f.get("acodec") not in (None, "none") else 0,
        )
    return max(candidates, key=score)["format_id"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--task-id", required=True)
    args = parser.parse_args()

    task_id = args.task_id.strip()
    if not TASK_ID_RE.match(task_id):
        print("Invalid task_id", file=sys.stderr)
        sys.exit(2)

    os.makedirs(RESULTS_DIR, exist_ok=True)
    out_path = os.path.join(RESULTS_DIR, f"{task_id}.json")

    result = {
        "ok": False,
        "task_id": task_id,
        "input_url": args.url,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

    try:
        opts = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
            "extract_flat": False,
            "socket_timeout": 25,
            "retries": 2,
        }
        cookies_path = os.environ.get("YTDLP_COOKIES_FILE")
        if cookies_path and os.path.isfile(cookies_path):
            opts["cookies"] = cookies_path

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(args.url, download=False)

        if not info:
            raise RuntimeError("未获取到视频信息。")
        if info.get("_type") == "playlist":
            entries = info.get("entries") or []
            if not entries:
                raise RuntimeError("播放列表为空。")
            info = next((e for e in entries if e), None)
            if not info:
                raise RuntimeError("播放列表中没有可用条目。")

        formats = [nf for f in (info.get("formats") or []) if (nf := normalize_format(f))]
        result.update({
            "ok": True,
            "id": info.get("id"),
            "title": info.get("title") or "未命名视频",
            "uploader": info.get("uploader") or info.get("channel") or "",
            "uploader_url": info.get("uploader_url") or info.get("channel_url") or "",
            "channel": info.get("channel") or "",
            "duration": info.get("duration"),
            "view_count": info.get("view_count"),
            "like_count": info.get("like_count"),
            "comment_count": info.get("comment_count"),
            "upload_date": info.get("upload_date") or "",
            "timestamp": info.get("timestamp"),
            "description": (info.get("description") or "")[:4000],
            "thumbnail": info.get("thumbnail") or "",
            "webpage_url": info.get("webpage_url") or args.url,
            "extractor": info.get("extractor") or "",
            "extractor_key": info.get("extractor_key") or "",
            "categories": info.get("categories") or [],
            "tags": (info.get("tags") or [])[:20],
            "subtitles": list((info.get("subtitles") or {}).keys())[:20],
            "automatic_captions": list((info.get("automatic_captions") or {}).keys())[:20],
            "formats": formats,
        })
        result["recommended"] = {
            "best": pick_best(formats, lambda f: f["has_video"] and f["has_audio"])
                    or pick_best(formats, lambda f: f["has_video"]),
            "best_video": pick_best(formats, lambda f: f["has_video"]),
            "best_audio": pick_best(formats, lambda f: f["has_audio"] and not f["has_video"]),
        }
        if not formats:
            result["ok"] = False
            result["error"] = "已获取视频信息，但平台上没有可提取的直接媒体流。"
    except Exception as exc:  # noqa: BLE001
        result["error"] = friendly_error(exc)
        result["error_detail"] = f"{type(exc).__name__}: {exc}"[:1000]
        print(traceback.format_exc(), file=sys.stderr)

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    print("RESULT_WRITTEN", out_path, "ok=", result["ok"])
    sys.exit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()

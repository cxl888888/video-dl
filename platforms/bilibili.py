"""B站视频下载器 — 基于 yt-dlp"""

import os
import shutil
import yt_dlp


def download(url: str, output_dir: str = ".", quality: str = "best") -> str:
    """下载 B站视频（最高画质，自动合并音视频）

    Args:
        url: 视频链接（支持 BV号、ep号、短链接等）
        output_dir: 保存目录
        quality: best / 1080 / 720 / 480

    Returns:
        下载后的文件路径
    """
    os.makedirs(output_dir, exist_ok=True)
    template = os.path.join(output_dir, "%(title).100s.%(ext)s")

    quality_fmt = {
        "best": "bestvideo+bestaudio/best",
        "1080": "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
        "720": "bestvideo[height<=720]+bestaudio/best[height<=720]",
        "480": "bestvideo[height<=480]+bestaudio/best[height<=480]",
    }

    # === aria2c 外部下载器 ===
    # 16 条 TCP 连接同时下载同一个文件的不同分片，绕过 CDN 单连接限速
    _use_aria2 = shutil.which("aria2c") is not None
    if _use_aria2:
        print(f"  下载器: aria2c (16 连接分片并行)")
    else:
        print(f"  下载器: yt-dlp 内置（安装 aria2 可大幅提速 → winget install aria2）")

    opts = {
        "format": quality_fmt.get(quality, quality_fmt["best"]),
        "merge_output_format": "mp4",
        "outtmpl": template,
        "retries": 3,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 16,  # DASH 分片并行下载
        "quiet": True,
        "no_warnings": True,
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Referer": "https://www.bilibili.com/",
        },
        "progress_hooks": [_progress_hook],
    }

    # aria2c 可用时启用外部下载器
    if _use_aria2:
        opts["external_downloader"] = "aria2c"
        opts["external_downloader_args"] = {
            "aria2c": [
                "-x", "16",   # 对同一服务器最大连接数
                "-s", "16",   # 文件分片数
                "-k", "1M",   # 每个分片最小 1MB
                "--file-allocation", "none",       # 跳过预分配，秒速开始
                "--summary-interval", "0",          # 不输出 aria2 自己的进度
                "--console-log-level", "error",     # 只输出错误
            ],
        }

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filepath = ydl.prepare_filename(info)
        # 如果合并了格式，路径可能不同
        if os.path.exists(filepath):
            return filepath
        # 尝试找合并后的 mp4
        base = os.path.splitext(filepath)[0]
        for ext in [".mp4", ".mkv", ".flv"]:
            candidate = base + ext
            if os.path.exists(candidate):
                return candidate
        return filepath


_last_pct = 0


def _progress_hook(d):
    """下载进度回调"""
    global _last_pct
    if d["status"] == "downloading":
        total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
        downloaded = d.get("downloaded_bytes", 0)
        if total > 0:
            pct = downloaded / total * 100
            if abs(pct - _last_pct) >= 5 or pct >= 100:
                _last_pct = pct
                bar_len = 20
                filled = int(bar_len * pct / 100)
                bar = "=" * filled + "-" * (bar_len - filled)
                size_mb = total / 1024 / 1024
                dl_mb = downloaded / 1024 / 1024
                print(f"\r  [{bar}] {pct:5.1f}%  {dl_mb:.1f}/{size_mb:.1f}MB", end="", flush=True)
    elif d["status"] == "finished":
        print(f"\r  下载完成{' ' * 40}")
        _last_pct = 0

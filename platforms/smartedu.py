"""国家中小学智慧教育平台（basic.smartedu.cn）视频下载器

技术链路（全部公开接口，无需登录，2026-09 实测打通）：
1. 静态详情 JSON  →  标题 + 各清晰度 m3u8 地址
   https://s-file-1.ykt.cbern.com.cn/zxx/ndrs/special_edu/resources/details/{contentId}.json
2. m3u8 为 AES-128 加密 HLS，密钥走 ndvideo-key.ykt.eduyun.cn 三步流程：
   GET {keyUrl}/signs → nonce
   sign = MD5(nonce + keyId)[:16]
   GET {keyUrl}?nonce=&sign= → base64(AES-ECB(真密钥))，用 sign 作密钥解密
3. 多线程并行下载 TS 分片 → 本地改写 m3u8（key 指向本地文件）→ ffmpeg -c copy 合流 mp4
"""

import base64
import hashlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

from platforms.douyin import _sanitize_title

# ═══════════════════════════════════════════════════════════════
# 常量
# ═══════════════════════════════════════════════════════════════

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
_HEADERS = {"User-Agent": _UA, "Referer": "https://basic.smartedu.cn/"}

# 详情 JSON 模板（按顺序尝试，覆盖不同栏目；special_edu 覆盖德育/思政 sedu 频道）
_DETAIL_TEMPLATES = [
    "https://s-file-1.ykt.cbern.com.cn/zxx/ndrs/special_edu/resources/details/{cid}.json",
    "https://s-file-1.ykt.cbern.com.cn/ndrv2/resources/tch_material/details/{cid}.json",
]

_SEG_WORKERS = 8        # 分片并行下载线程数
_SEG_RETRIES = 3        # 单个分片失败重试次数


# ═══════════════════════════════════════════════════════════════
# 公开 API
# ═══════════════════════════════════════════════════════════════

def fetch_video_info(url: str) -> dict:
    """解析链接并获取视频信息（标题 + 各清晰度流地址）

    Returns:
        {
            "content_id": str,
            "title": str,
            "streams": {1080: [url, ...], 720: [...], 480: [...], 360: [...]},
        }
    """
    m = re.search(r"contentId=([0-9a-fA-F-]{36})", url)
    if not m:
        raise ValueError("链接中未找到 contentId，请复制完整视频详情页链接")

    cid = m.group(1)
    data = None
    last_err = None
    for tpl in _DETAIL_TEMPLATES:
        try:
            r = requests.get(tpl.format(cid=cid), headers=_HEADERS, timeout=30)
            r.raise_for_status()
            data = r.json()
            break
        except Exception as e:
            last_err = e
    if data is None:
        raise ValueError(f"获取视频详情失败: {last_err}")

    title = (data.get("global_title") or {}).get("zh-CN") or data.get("title") or cid

    # 按分辨率分组 ti_items 里的 m3u8 地址（每个分辨率有 r1/r2/r3 三个镜像）
    streams = {}
    for item in data.get("ti_items", []):
        for storage in item.get("ti_storages", []):
            if not isinstance(storage, str) or not storage.endswith(".m3u8"):
                continue
            mres = re.search(r"-(\d+)x(\d+)-", storage)
            if not mres:
                continue
            height = int(mres.group(2))
            streams.setdefault(height, []).append(storage)

    return {"content_id": cid, "title": title, "streams": streams}


def fetch_series(url: str) -> dict:
    """列出一个视频所在的系列清单（当前视频 + 平台推荐接口返回的同系列）

    平台没有公开的课程目录接口（静态目录端点已废弃 403），
    「相关推荐」接口（recommend/v2/libraries/{library_id}/resource/{contentId}/recommend）
    实测返回本系列完整清单（top_limit=50 足够覆盖常规系列）。

    Returns:
        {
            "library_id": str,
            "folder": str,     # 系列名（各标题最长公共前缀，用作批量下载子目录）
            "videos": [{"content_id", "title", "url"}, ...],  # 当前视频排第一
        }
    """
    info = fetch_video_info(url)
    cid = info["content_id"]

    # library_id 与频道参数从原链接透传（不同频道 URL 参数一致）
    params = {}
    for key in ("contentType", "catalogType", "subCatalog", "library_id"):
        m = re.search(rf"[?&]{key}=([^&]+)", url)
        if m:
            params[key] = m.group(1)
    library_id = params.get("library_id", "")

    videos = [{"content_id": cid, "title": info["title"], "url": url}]
    seen = {cid}

    if library_id:
        api = (
            "https://x-api.ykt.eduyun.cn/proxy/recommend/v2/libraries/"
            f"{library_id}/resource/{cid}/recommend?top_limit=50"
        )
        try:
            r = requests.get(api, headers=_HEADERS, timeout=30)
            r.raise_for_status()
            for item in r.json().get("items", []):
                rid = item.get("resource_id", "")
                if not rid or rid in seen or item.get("resource_type") != "assets_video":
                    continue
                seen.add(rid)
                # 用原链接模板替换 contentId，保证频道参数一致
                detail_url = re.sub(r"contentId=[0-9a-fA-F-]{36}", f"contentId={rid}", url)
                videos.append({
                    "content_id": rid,
                    "title": item.get("title") or rid,
                    "url": detail_url,
                })
        except Exception:
            pass  # 推荐接口失败不致命，至少返回当前视频

    # 系列名 = 标题最长公共前缀（去尾部｜与空白），用于批量下载子目录
    titles = [v["title"] for v in videos]
    folder = titles[0]
    for t in titles[1:]:
        while folder and not t.startswith(folder):
            folder = folder[:-1]
    folder = folder.rstrip("｜| \t")
    folder = folder[:50] if folder else "系列视频"

    return {"library_id": library_id, "folder": folder, "videos": videos}


def download_many(urls: list, output_dir: str = ".", quality: str = "best",
                  folder: str = "系列视频",
                  progress_cb=None, log_cb=None) -> list:
    """批量下载多个视频到 {output_dir}/{folder}/ 子目录

    Args:
        urls: 视频详情页链接列表
        progress_cb: 总进度回调 (pct: float, status_text: str | None)
        log_cb: 日志回调 (msg: str)

    Returns:
        成功下载的文件路径列表（失败项记日志跳过，不中断整体）
    """
    log = log_cb or (lambda m: print(f"  {m}"))
    prog = progress_cb or (lambda pct, status: None)

    out_sub = os.path.join(output_dir, folder)
    os.makedirs(out_sub, exist_ok=True)
    log(f"批量下载 {len(urls)} 个视频 → {out_sub}")

    results = []
    for i, u in enumerate(urls):
        base = i / len(urls) * 100

        def _inner(pct, status):
            overall = base + pct / len(urls)
            text = f"[{i+1}/{len(urls)}] " + (status or "")
            prog(overall, text)

        try:
            fp = download(u, out_sub, quality, progress_cb=_inner, log_cb=log)
            results.append(fp)
        except Exception as e:
            log(f"  [{i+1}/{len(urls)}] 失败跳过: {e}")

    prog(100, f"完成 {len(results)}/{len(urls)}")
    log(f"批量完成: 成功 {len(results)} / 共 {len(urls)}")
    return results


def download(url: str, output_dir: str = ".", quality: str = "best",
             progress_cb=None, log_cb=None) -> str:
    """下载视频

    Args:
        url: 视频详情页链接（含 contentId 参数）
        output_dir: 保存目录
        quality: best / 1080 / 720 / 480（按不超过该高度的最高档选择）
        progress_cb: 进度回调 (pct: float, status_text: str | None)
        log_cb: 日志回调 (msg: str)

    Returns:
        下载后的 mp4 文件路径
    """
    log = log_cb or (lambda m: print(f"  {m}"))
    prog = progress_cb or (lambda pct, status: None)

    info = fetch_video_info(url)
    cid = info["content_id"]
    log(f"标题: {_sanitize_title(info['title'], 80)}")

    streams = info["streams"]
    if not streams:
        raise ValueError("未找到视频流（可能是文档类资源，本工具仅支持视频）")

    # 画质映射：选不超过目标高度的最高档；没有更高档时取平台最低档
    target = {"best": 1080, "1080": 1080, "720": 720, "480": 480}.get(quality, 1080)
    available = [h for h in streams if h <= target]
    height = max(available) if available else min(streams)
    log(f"画质: {height}p")

    # 1. 取 m3u8（多镜像依次尝试）
    playlist = None
    base_url = None
    last_err = None
    for m3u8_url in streams[height]:
        try:
            r = requests.get(m3u8_url, headers=_HEADERS, timeout=30)
            r.raise_for_status()
            playlist = r.text
            base_url = m3u8_url.rsplit("/", 1)[0]
            break
        except Exception as e:
            last_err = e
    if playlist is None:
        raise ValueError(f"获取播放列表失败: {last_err}")

    # 2. 解析分片清单 + 密钥信息
    segments = re.findall(r"#EXTINF:[\d.]+,?\s*\n(\S+)", playlist)
    durations = [float(x) for x in re.findall(r"#EXTINF:([\d.]+),", playlist)]
    if not segments:
        raise ValueError("播放列表为空或格式异常")
    total_dur = sum(durations)
    log(f"分片: {len(segments)} 个  时长: {total_dur/60:.1f} 分钟")

    key_match = re.search(r'#EXT-X-KEY:METHOD=AES-128,URI="([^"]+)"(?:,IV=0x([0-9a-fA-F]+))?', playlist)
    if not key_match:
        raise ValueError("播放列表缺少加密信息（非 AES-128 流？）")

    # 3. 三步密钥流程 → 真 AES key
    key_bytes = _fetch_hls_key(key_match.group(1))

    # 4. 临时目录：本地 m3u8（key 指向本地）+ 分片
    tmp_dir = os.path.join(output_dir, f".smartedu_tmp_{cid}")
    os.makedirs(tmp_dir, exist_ok=True)
    try:
        with open(os.path.join(tmp_dir, "key.bin"), "wb") as f:
            f.write(key_bytes)
        local_playlist = re.sub(r'URI="[^"]+"', 'URI="key.bin"', playlist)
        with open(os.path.join(tmp_dir, "local.m3u8"), "w", encoding="utf-8") as f:
            f.write(local_playlist)

        # 5. 并行下载分片
        t0 = time.time()
        done = [0]
        bytes_done = [0]
        lock = threading.Lock()

        def _one(seg):
            seg_url = f"{base_url}/{seg}"
            for attempt in range(1, _SEG_RETRIES + 1):
                try:
                    r = requests.get(seg_url, headers=_HEADERS, timeout=60)
                    r.raise_for_status()
                    path = os.path.join(tmp_dir, seg)
                    with open(path, "wb") as f:
                        f.write(r.content)
                    return seg, len(r.content)
                except Exception:
                    if attempt == _SEG_RETRIES:
                        raise
                    time.sleep(1)

        log(f"正在下载 {len(segments)} 个分片（{_SEG_WORKERS} 线程并行）...")
        with ThreadPoolExecutor(max_workers=_SEG_WORKERS) as pool:
            futures = {pool.submit(_one, s): s for s in segments}
            for fut in as_completed(futures):
                seg, size = fut.result()
                with lock:
                    done[0] += 1
                    bytes_done[0] += size
                    elapsed = time.time() - t0
                    pct = done[0] / len(segments) * 100
                    speed = bytes_done[0] / elapsed if elapsed > 0 else 0
                    eta = (len(segments) - done[0]) / (done[0] / elapsed) if done[0] > 0 else 0
                    status = (
                        f"{done[0]}/{len(segments)} 分片"
                        f"  |  {bytes_done[0]/1024/1024:.0f} MB"
                        f"  |  {speed/1024/1024:.1f} MB/s"
                        f"  |  剩余 {int(eta)}s"
                    )
                prog(pct, status)

        # 6. ffmpeg 本地合流（-c copy 无转码，秒级完成）
        prog(100, "合并中...")
        title = _sanitize_title(info["title"], 80) or cid
        out_path = os.path.join(output_dir, f"{title}.mp4")
        c = 1
        while os.path.exists(out_path):
            out_path = os.path.join(output_dir, f"{title}_{c}.mp4")
            c += 1

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("未找到 ffmpeg，请安装并加入 PATH")
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-allowed_extensions", "ALL",
            "-i", os.path.join(tmp_dir, "local.m3u8"),
            "-c", "copy", "-movflags", "+faststart",
            out_path,
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if result.returncode != 0 or not os.path.exists(out_path):
            raise RuntimeError(f"ffmpeg 合并失败: {result.stderr.strip()[:300]}")

        size = os.path.getsize(out_path)
        elapsed = time.time() - t0
        log(f"完成: {out_path}")
        log(f"  大小: {size/1024/1024:.1f} MB  耗时: {int(elapsed)}s  "
            f"平均速率: {size/elapsed/1024/1024:.1f} MB/s")
        return out_path

    finally:
        # 清理临时分片目录（合并成功后无保留价值）
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ═══════════════════════════════════════════════════════════════
# 内部实现
# ═══════════════════════════════════════════════════════════════

def _fetch_hls_key(key_uri: str) -> bytes:
    """三步流程取回并解密 HLS 的 AES-128 真密钥

    1. GET {key_uri}/signs            → {"nonce": "..."}
    2. sign = MD5(nonce + key_id)[:16]
    3. GET {key_uri}?nonce=&sign=     → {"key": base64(AES-ECB(真密钥))}
    4. 用 sign 作 AES-ECB 密钥解密 → 16 字节真密钥
    """
    key_id = key_uri.rsplit("/", 1)[-1]

    r = requests.get(f"{key_uri}/signs", headers=_HEADERS, timeout=30)
    r.raise_for_status()
    nonce = r.json().get("nonce")
    if not nonce:
        raise RuntimeError("密钥接口未返回 nonce")

    sign = hashlib.md5((nonce + key_id).encode()).hexdigest()[:16]
    r = requests.get(f"{key_uri}?nonce={nonce}&sign={sign}", headers=_HEADERS, timeout=30)
    r.raise_for_status()
    enc_key = r.json().get("key")
    if not enc_key:
        raise RuntimeError("密钥接口未返回 key")

    try:
        return unpad(AES.new(sign.encode(), AES.MODE_ECB).decrypt(
            base64.b64decode(enc_key)), 16)
    except Exception as e:
        raise RuntimeError(f"AES 密钥解密失败（平台密钥流程可能已变更）: {e}")


if __name__ == "__main__":
    # 命令行直接调用：python -m platforms.smartedu <链接>
    if len(sys.argv) < 2:
        print("用法: python -m platforms.smartedu <视频详情页链接>")
        sys.exit(1)
    out = download(sys.argv[1], output_dir="downloads", quality="best")
    print(f"\n  {out}")

"""抖音视频下载器 — patchright 浏览器 + 主动触发 API

原理：
1. 无头浏览器打开抖音视频页（等到 domcontentloaded 即可，不等 SPA 完整启动）
2. 在页面 JS 环境里主动 fetch aweme/detail API —— 抖音自己的 fetch
   拦截器会自动补上 X-Bogus 签名，纯 Python 无法计算的签名难题就此绕过
3. 解析返回 JSON：视频帖取 bit_rate 列表选最高码率 CDN 直链；
   图文帖（/note/）取 images 数组批量下载

为什么不用登录态：
付费视频经实测 Web 版 API 只返回预览版，登录态解决不了，反而因加载
217MB 持久化 Profile 拖慢启动。2026-08-20 起停用，免费视频无需登录。
（登录相关代码保留在本文件底部备用，见 login()）
"""

import os
import re
import sys
import time
import urllib.request
from typing import Optional


# ═══════════════════════════════════════════════════════════════
# 常量
# ═══════════════════════════════════════════════════════════════

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# aweme/detail API 模板（页面 JS 的 fetch 拦截器会自动补 X-Bogus/a_bogus 签名）
_API_TEMPLATE = (
    "https://www.douyin.com/aweme/v1/web/aweme/detail/"
    "?device_platform=webapp&aid=6383&channel=channel_pc_web"
    "&pc_client_type=1&version_code=190500&version_name=19.5.0"
    "&cookie_enabled=true&screen_width=1920&screen_height=1080"
    "&browser_language=zh-CN&browser_platform=Win32"
    "&browser_name=Chrome&browser_version=131.0.0.0"
    "&browser_online=true&engine_name=Blink&engine_version=131.0.0.0"
    "&os_name=Windows&os_version=10&cpu_core_num=16&device_memory=8"
    "&platform=PC&downlink=10&effective_type=4g&round_trip_time=50"
    "&aweme_id={aweme_id}"
)

# 页面内执行的 fetch 脚本：走被抖音拦截器包装过的 window.fetch，自动带签名
_FETCH_JS = """async (apiUrl) => {
    try {
        const r = await window.fetch(apiUrl, {method: 'GET', credentials: 'include'});
        const text = await r.text();
        if (r.status !== 200) return null;
        const j = JSON.parse(text);
        const aweme = j.aweme_detail;
        if (!aweme) return null;
        const video = aweme.video || {};
        // 图文帖（/note/）没有 video 流，只有 images 数组；
        // origin_url_list 是原图直链，缺失时回退 url_list
        const images = (aweme.images || []).map(img => {
            const list = (img.origin_url_list && img.origin_url_list.length)
                ? img.origin_url_list : (img.url_list || []);
            return list[0] || '';
        }).filter(u => u);
        if (!video.bit_rate && !images.length) return null;
        return {
            desc: aweme.desc || '',
            duration: aweme.duration || 0,
            bit_rate: video.bit_rate || [],
            images: images,
        };
    } catch (e) {
        return null;
    }
}"""


# ═══════════════════════════════════════════════════════════════
# 浏览器引擎
# ═══════════════════════════════════════════════════════════════

def _sync_playwright():
    """优先 patchright（自带反检测补丁），未安装则回退 playwright"""
    try:
        from patchright.sync_api import sync_playwright
        return sync_playwright, "patchright"
    except ImportError:
        from playwright.sync_api import sync_playwright
        return sync_playwright, "playwright"


def _block_static(ctx):
    """拦截图片/视频/字体请求，加快页面导航（JS 执行不受影响）"""
    blocked = {"image", "media", "font"}

    def handler(route):
        if route.request.resource_type in blocked:
            route.abort()
        else:
            route.continue_()

    ctx.route("**/*", handler)


def _merge_aweme(result: dict, data: dict) -> None:
    """从 aweme/detail API 响应中提取视频或图文元数据"""
    aweme = data.get("aweme_detail") or {}
    if not aweme:
        return
    result["desc"] = aweme.get("desc", "")
    result["duration"] = aweme.get("duration", 0)
    if aweme.get("video"):
        result["bit_rate"] = aweme.get("video", {}).get("bit_rate", [])
    # 图文帖：origin_url_list 原图优先，缺失回退 url_list
    if aweme.get("images"):
        urls = []
        for img in aweme["images"]:
            url_list = img.get("origin_url_list") or img.get("url_list") or []
            if url_list:
                urls.append(url_list[0].replace("\\u0026", "&"))
        result["images"] = urls


def _sanitize_title(desc: str, max_len: int = 80) -> str:
    """清理 desc 中的非法文件名字符，生成可用的 Windows 文件名

    抖音 desc 可能包含换行符等控制字符，直接拼路径会触发 Errno 22
    （Invalid argument）。按顺序处理：
    1. 控制字符（含 \\n \\r \\t）→ 空格
    2. Windows 文件名保留字符 → _
    3. 合并连续空白并去首尾
    4. 结尾的点/空格（Windows 不允许）→ 删除
    """
    title = re.sub(r"[\x00-\x1f\x7f]", " ", desc)
    title = re.sub(r'[\\/:*?"<>|]', "_", title)
    title = re.sub(r"\s+", " ", title).strip()
    title = re.sub(r"[. ]+$", "", title)
    return title[:max_len] or "douyin"


# ═══════════════════════════════════════════════════════════════
# 公开 API
# ═══════════════════════════════════════════════════════════════

def download(url: str, output_dir: str = ".", quality: str = "best") -> str:
    """下载抖音视频（无水印最高画质）或图文帖图片

    原理：
    1. 无头浏览器打开抖音视频页
    2. 主动触发 aweme/detail API（页面 JS 自动补 X-Bogus 签名）
    3. 视频帖：提取最高码率的 CDN 直链；图文帖：提取 images 原图直链
    4. 直接下载

    Args:
        url: 抖音视频/图文链接（支持短链接 v.douyin.com 和完整链接）
        output_dir: 保存目录
        quality: best / 1080 / 720 / 480（仅视频帖生效）

    Returns:
        视频帖返回文件路径，图文帖返回图片子目录路径
    """
    os.makedirs(output_dir, exist_ok=True)

    t0 = time.time()
    print("  正在启动浏览器获取视频信息...")
    video_info = _fetch_video_info(url)
    print(f"  视频信息获取完成，耗时 {time.time() - t0:.1f}s")

    if not video_info:
        raise RuntimeError("无法获取视频信息，请检查链接是否正确")

    desc = video_info.get("desc", "douyin")
    # 清理文件名中的非法字符（控制字符 + Windows 保留字符）
    title = _sanitize_title(desc)

    # 图文帖分支：/note/ 链接的 API 响应没有 video 流，只有 images 数组
    bit_rates = video_info.get("bit_rate", [])
    images = video_info.get("images") or []
    if not bit_rates and images:
        print(f"  图文帖，共 {len(images)} 张图片")
        return _download_images(images, title, output_dir)

    # 选择画质：bit_rate 数组已按码率降序排列
    if not bit_rates:
        raise RuntimeError("未找到可下载的视频流")

    # quality 参数映射到码率选择
    quality_index = {"best": 0, "1080": 0, "720": 1, "480": 2}.get(quality, 0)
    selected = bit_rates[min(quality_index, len(bit_rates) - 1)]

    play_addr = selected.get("play_addr", {})
    url_list = play_addr.get("url_list", [])
    if not url_list:
        raise RuntimeError("未找到视频下载地址")

    video_url = url_list[0]
    # 清理 URL 中的反斜杠转义
    video_url = video_url.replace("\\u0026", "&")

    # 获取时长和码率信息
    duration_ms = video_info.get("duration", 0)
    bitrate_bps = selected.get("bit_rate", 0)

    print(f"  标题: {title}")
    print(f"  时长: {duration_ms / 1000:.0f}s  码率: {bitrate_bps / 1000:.0f}kbps")
    print(f"  正在下载...")

    # 免费视频 CDN 无需 cookies（登录态方案已停用 2026-08-20）
    filepath = _download_video(video_url, title, output_dir)
    return filepath


def _fetch_video_info(url: str, poll_interval: float = 1.0, max_wait: float = 30.0) -> Optional[dict]:
    """打开抖音视频页，主动触发 aweme/detail API 获取视频元数据

    双通道，谁先到用谁：
    1. 页面自然 API 响应（页面自己的 JS 启动后发出的请求）
    2. 我们主动 fetch —— 签名器就位后每次调用自动带签名，轮询重试

    不依赖页面 SPA 完整启动（那是 ~20s 的大头），domcontentloaded 即开始尝试。
    """
    result = {}

    def on_response(resp):
        if not result:
            if "aweme/v1/web/aweme/detail" in resp.url and "aweme_id" in resp.url:
                try:
                    data = resp.json()
                    _merge_aweme(result, data)
                except Exception:
                    pass

    sp, engine = _sync_playwright()
    print(f"  浏览器引擎: {engine}")

    with sp() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(
                user_agent=_UA,
                viewport={"width": 1280, "height": 800},
                locale="zh-CN",
            )
            _block_static(ctx)

            page = ctx.new_page()
            page.on("response", on_response)
            page.goto(url, wait_until="domcontentloaded", timeout=30000)

            # 短链跳转后从最终 URL 提取 aweme_id
            m = re.search(r"/(?:video|note)/(\d{10,})", page.url)
            if not m:
                m = re.search(r"(?:aweme_id|video_id)=(\d{10,})", url)
            if not m:
                raise RuntimeError("无法从链接中识别视频 ID")
            aweme_id = m.group(1)

            deadline = time.time() + max_wait
            while not result and time.time() < deadline:
                try:
                    data = page.evaluate(
                        _FETCH_JS, _API_TEMPLATE.format(aweme_id=aweme_id)
                    )
                    if data:
                        result.update(data)
                        break
                except Exception:
                    pass  # 页面还在加载/签名器未就位，稍后重试
                time.sleep(poll_interval)
        finally:
            browser.close()

    if not result:
        raise RuntimeError(
            "浏览器方案失败：API 未返回数据"
            "（链接可能失效，或抖音触发了风控，稍后重试）"
        )
    return result


def _download_video(url: str, title: str, output_dir: str) -> str:
    """下载视频文件，带进度条（256KB 缓冲区，回调频率 ~40/s）"""
    ext = ".mp4"
    filepath = os.path.join(output_dir, f"{title}{ext}")

    # 避免覆盖已有文件
    counter = 1
    while os.path.exists(filepath):
        filepath = os.path.join(output_dir, f"{title}_{counter}{ext}")
        counter += 1

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://www.douyin.com/",
    }

    req = urllib.request.Request(url, headers=headers)

    with urllib.request.urlopen(req) as resp:
        total_size = int(resp.headers.get("Content-Length", 0))
        downloaded = 0
        chunk_size = 256 * 1024  # 256KB 缓冲区 (vs urlretrieve 的 8KB)

        with open(filepath, "wb") as f:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if total_size > 0:
                    pct = min(downloaded / total_size * 100, 100)
                    bar_len = 20
                    filled = int(bar_len * pct / 100)
                    bar = "=" * filled + "-" * (bar_len - filled)
                    dl_mb = downloaded / 1024 / 1024
                    total_mb = total_size / 1024 / 1024
                    print(
                        f"\r  [{bar}] {pct:5.1f}%  {dl_mb:.1f}/{total_mb:.1f}MB",
                        end="",
                        flush=True,
                    )

    print(f"\r  下载完成{' ' * 40}")
    return filepath


def _download_images(urls, title, output_dir, log=None, prog=None):
    """批量下载图文帖图片到 {output_dir}/{title}/ 子目录

    扩展名从 CDN 链接推断（jpeg/png/webp），失败回退 .jpg。
    log: 日志回调，默认 print（GUI 传入自己的日志窗口回调）
    prog: 进度回调 prog(pct, status)，默认 None（控制台打印每张完成状态）
    返回子目录路径。
    """
    log = log or print
    folder = os.path.join(output_dir, title)
    os.makedirs(folder, exist_ok=True)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://www.douyin.com/",
    }

    total = len(urls)
    width = len(str(total))
    for i, url in enumerate(urls):
        m = re.search(r"\.(jpe?g|png|webp)(?:$|\?)", url, re.IGNORECASE)
        ext = f".{m.group(1).lower()}" if m else ".jpg"
        filepath = os.path.join(folder, f"{i + 1:0{width}d}{ext}")
        counter = 1
        while os.path.exists(filepath):
            filepath = os.path.join(folder, f"{i + 1:0{width}d}_{counter}{ext}")
            counter += 1

        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req) as resp:
            total_size = int(resp.headers.get("Content-Length", 0))
            downloaded = 0
            with open(filepath, "wb") as f:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if prog and total_size > 0:
                        prog(
                            (i + min(downloaded / total_size, 1.0)) / total * 100,
                            f"{i + 1}/{total} 张",
                        )

        if prog:
            prog((i + 1) / total * 100, f"{i + 1}/{total} 张")
        log(f"  [{i + 1}/{total}] {os.path.basename(filepath)}"
            f"  {downloaded / 1024:.0f}KB")

        # 间隔 0.5s 防限流（与小红书一致）
        if i < total - 1:
            time.sleep(0.5)

    return folder


# ═══════════════════════════════════════════════════════════════
# 登录态方案（已停用 2026-08-20，保留备用）
# ═══════════════════════════════════════════════════════════════
# 付费视频经实测失败：Web 版 API 对账号只返回预览版，登录态解决不了，
# 反而因加载 217MB 持久化 Profile 让浏览器启动明显变慢。已放弃。
# 如日后想重试：登录后在 _fetch_video_info 里给 browser.new_context 传
# user_data_dir=_get_profile_dir()，并恢复 cookies 提取。

def _get_profile_dir() -> str:
    """持久化浏览器 Profile 目录，保存抖音登录态"""
    dirpath = os.path.join(os.path.expanduser("~"), ".video_dl_dy_profile")
    os.makedirs(dirpath, exist_ok=True)
    return dirpath


def _profile_exists() -> bool:
    """检查是否有已登录的 Profile（判断目录下是否有 cookies 文件）"""
    profile = _get_profile_dir()
    # Patchright/Chromium 会在 Profile 目录下创建这些文件
    for marker in ("Default/Cookies", "Cookies", "Local State"):
        if os.path.exists(os.path.join(profile, marker)):
            return True
    return False


def login():
    """打开可见浏览器，手动登录抖音，保存登录态（登录态方案已停用）

    运行后会在桌面打开一个 Chromium 窗口，请在窗口中扫码或手机号登录。
    登录成功后按 Enter 键确认，cookies 会自动保存到 ~/.video_dl_dy_profile/

    用法:
        python -m platforms.douyin login
    """
    from playwright.sync_api import sync_playwright

    profile_dir = _get_profile_dir()
    print(f"Profile 目录: {profile_dir}")
    print("正在打开浏览器...")
    print()
    print("  ╔══════════════════════════════════════╗")
    print("  ║  请在浏览器中登录抖音（扫码/手机号）  ║")
    print("  ║  登录成功后回到此处按 Enter 键。       ║")
    print("  ╚══════════════════════════════════════╝")
    print()

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            profile_dir,
            headless=False,
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1280, "height": 900},
            locale="zh-CN",
        )
        page = context.new_page()
        page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
        print("浏览器已打开，请登录...")

        input("按 Enter 键完成登录...")
        context.close()

    print()
    if _profile_exists():
        print("登录态已保存！（注意：登录态方案当前已停用，需手动恢复代码）")
    else:
        print("未检测到登录态，请重试。确保在浏览器中完成登录后再按 Enter。")


# ═══════════════════════════════════════════════════════════════
# CLI 入口（python -m platforms.douyin login）
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "login":
        login()
    else:
        print("用法: python -m platforms.douyin login")
        print("      登录抖音账号，保存登录态。")
        print("      注意：登录态方案已停用（2026-08-20），仅保留备用。")

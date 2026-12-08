"""小红书图片下载器 — 浏览器增强方案（Playwright 持久化 Profile）

优先使用 HTTP 快路径（~1s），失败时自动切换到 Playwright 浏览器。
持久化 Profile 保存登录态，登录一次，cookies 永不过期。
"""

import os
import re
import json
import time
import requests
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.xiaohongshu.com/",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

IMG_HEADERS = {
    "User-Agent": HEADERS["User-Agent"],
    "Referer": "https://www.xiaohongshu.com/",
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}

# 静默打印目标：小米打印机 Wi-Fi 入口（WSD 通路，不受 USB 线故障影响）
PRINTER_NAME = "YOUR_WINDOWS_PRINTER_NAME"


# ═══════════════════════════════════════════════════════════════
# 公开 API
# ═══════════════════════════════════════════════════════════════

def download(url: str, output_dir: str = ".", quality: str = "best") -> str:
    """下载小红书笔记中的所有图片

    Args:
        url: 小红书笔记链接
        output_dir: 保存目录
        quality: 无画质选项，保留参数仅为接口兼容

    Returns:
        保存目录路径
    """
    os.makedirs(output_dir, exist_ok=True)

    note_id = _extract_note_id(url)
    print(f"  笔记ID: {note_id}")

    note_data = fetch_note_data(url, note_id)

    title = note_data.get("title", "未命名")
    img_list = note_data.get("imageList", [])

    if not img_list:
        raise RuntimeError("该笔记没有图片（可能是视频笔记）")

    print(f"  标题: {title}")
    print(f"  图片: {len(img_list)} 张")

    safe_title = re.sub(r'[\\/:*?"<>|#\[\]]', '', title)[:30].strip() or note_id[-8:]
    save_dir = os.path.join(output_dir, f"小红书_{safe_title}")
    os.makedirs(save_dir, exist_ok=True)

    print(f"  保存到: {save_dir}")
    for i, img in enumerate(img_list):
        img_url = img.get("urlDefault", "") or img.get("url", "")
        if not img_url:
            print(f"  [{i+1}/{len(img_list)}] 跳过：无可用URL")
            continue

        width = img.get("width", "?")
        height = img.get("height", "?")
        filename = f"{i+1:02d}_{width}x{height}.jpg"
        filepath = os.path.join(save_dir, filename)

        print(f"  [{i+1}/{len(img_list)}] {img_url[:70]}... ({width}x{height})", end=" ")

        try:
            r = requests.get(img_url, headers=IMG_HEADERS, timeout=60)
            r.raise_for_status()
            with open(filepath, "wb") as f:
                f.write(r.content)
            size_kb = len(r.content) / 1024
            print(f"OK {size_kb:.0f}KB")
        except Exception as e:
            print(f"FAIL {e}")

        time.sleep(0.5)

    count = len(os.listdir(save_dir))
    print(f"\n  完成！{count} 张图片已保存到 {save_dir}")

    # === 自动合并为 PDF ===
    pdf_path = os.path.join(output_dir, f"小红书_{safe_title}.pdf")
    try:
        pdf_file = _images_to_pdf(save_dir, pdf_path)
        if pdf_file:
            pdf_size = os.path.getsize(pdf_file)
            print(f"  已生成 PDF: {pdf_file} ({pdf_size / 1024 / 1024:.1f}MB)")
    except Exception as e:
        print(f"  PDF 生成失败: {e}")

    return save_dir


def _images_to_pdf(image_dir: str, output_pdf: str) -> str:
    """将目录中的图片按文件名排序合并为 PDF（无损，不压缩画质）

    Args:
        image_dir: 图片目录
        output_pdf: 输出 PDF 路径

    Returns:
        PDF 文件路径，失败返回空字符串
    """
    from PIL import Image

    exts = ('.jpg', '.jpeg', '.png', '.webp')
    images = sorted(
        f for f in os.listdir(image_dir) if f.lower().endswith(exts)
    )
    if not images:
        return ""

    frames = []
    for f in images:
        img = Image.open(os.path.join(image_dir, f))
        # PDF 不支持 RGBA/透明度，需转 RGB
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        elif img.mode != "RGB":
            img = img.convert("RGB")
        frames.append(img)

    frames[0].save(
        output_pdf, "PDF", save_all=True,
        append_images=frames[1:],
    )
    return output_pdf


def print_pdf(pdf_path: str, printer: str = PRINTER_NAME):
    """用 SumatraPDF 静默打印 PDF 到指定打印机

    SumatraPDF.exe（便携版）放在项目根目录，随 video_dl 文件夹分发。
    -silent 抑制所有弹窗，-print-to 打印完自动退出，全程无窗口。
    """
    import subprocess

    exe = Path(__file__).resolve().parent.parent / "SumatraPDF.exe"
    if not exe.exists():
        raise FileNotFoundError(
            f"未找到 {exe}\n"
            f"请将 SumatraPDF 便携版 exe 重命名为 SumatraPDF.exe 放到该位置。"
        )
    if not os.path.exists(pdf_path):
        raise FileNotFoundError(f"PDF 不存在: {pdf_path}")

    # pythonw 环境下防止闪出终端窗口
    CREATE_NO_WINDOW = 0x08000000
    subprocess.run(
        [str(exe), "-print-to", printer, "-silent", pdf_path],
        creationflags=CREATE_NO_WINDOW,
        timeout=120,
        check=True,
    )


def fetch_note_data(url: str, note_id: str) -> dict:
    """获取笔记数据 — HTTP 快路径优先，失败自动降级到浏览器

    GUI 也调用此函数，避免代码重复。
    """
    # 1. HTTP 快路径（~1秒）
    print("  正在获取笔记信息（HTTP）...")
    note_data = _fetch_note_data_http(url, note_id)
    if note_data is not None:
        return note_data

    # 2. 浏览器降级（~5秒，持久化 Profile）
    print("  HTTP 未获取到数据，切换到浏览器方案...")
    return _fetch_note_data_browser(url, note_id)


# ═══════════════════════════════════════════════════════════════
# 登录（持久化 Profile）
# ═══════════════════════════════════════════════════════════════

def login():
    """打开可见浏览器，手动登录小红书，保存登录态

    运行后会在桌面打开一个 Chromium 窗口，请在窗口中扫码或手机号登录。
    登录成功后关闭浏览器窗口即可，cookies 会自动保存到 ~/.video_dl_xhs_profile/

    用法:
        python -m platforms.xiaohongshu login
    """
    from playwright.sync_api import sync_playwright

    profile_dir = _get_profile_dir()
    print(f"Profile 目录: {profile_dir}")
    print("正在打开浏览器...")
    print()
    print("  ╔══════════════════════════════════════╗")
    print("  ║  请在浏览器中登录小红书（扫码/手机）  ║")
    print("  ║  登录成功后关闭浏览器窗口即可。       ║")
    print("  ╚══════════════════════════════════════╝")
    print()

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            profile_dir,
            headless=False,
            user_agent=HEADERS["User-Agent"],
            viewport={"width": 1280, "height": 900},
            locale="zh-CN",
        )
        page = context.new_page()
        page.goto("https://www.xiaohongshu.com/explore", wait_until="domcontentloaded")
        print("浏览器已打开，请登录...")
        print("（按 Enter 键确认已完成登录）")

        input()  # 等待用户按 Enter

        context.close()

    print()
    print("登录态已保存！现在可以正常下载小红书笔记了。")


# ═══════════════════════════════════════════════════════════════
# 内部实现
# ═══════════════════════════════════════════════════════════════

def _resolve_short_url(url: str) -> str:
    """展开 xhslink.com 短链为真实笔记链接（手动跟随重定向，最多 5 跳）

    短链形如 http://xhslink.com/o/xxxx，302 到带笔记ID和 xsec_token 的长链接。
    用 allow_redirects=False 逐跳读 Location，一旦出现 24 位笔记ID就停，
    避免继续跳到 /explore 首页丢失信息。
    """
    if "xhslink.com" not in url.lower():
        return url

    current = url
    for _ in range(5):
        try:
            resp = requests.get(current, headers=HEADERS,
                                timeout=15, allow_redirects=False)
        except Exception:
            break
        loc = resp.headers.get("Location", "")
        if not loc:
            break
        current = loc
        if re.search(r'[a-f0-9]{24}', current):
            break
    return current


def _extract_note_id(url: str) -> str:
    """从各种格式的小红书链接中提取笔记ID（xhslink 短链自动展开）"""
    url = _resolve_short_url(url)

    m = re.search(r'/(?:discovery/item|explore|a)/([a-f0-9]{24})', url)
    if m:
        return m.group(1)

    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    for key in ("note_id", "id", "item_id"):
        if key in params:
            return params[key][0]

    m = re.search(r'([a-f0-9]{24})', url)
    if m:
        return m.group(1)

    raise ValueError(f"无法从 URL 中提取笔记ID: {url}")


def _fetch_note_data_http(url: str, note_id: str) -> dict | None:
    """HTTP 快路径：直接请求页面，解析 __INITIAL_STATE__"""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        resp.raise_for_status()
    except Exception:
        return None

    if _is_error_page(resp.url):
        return None

    match = re.search(
        r'window\.__INITIAL_STATE__\s*=\s*({.*?})\s*</script>',
        resp.text, re.DOTALL
    )
    if not match:
        return None

    raw = match.group(1).replace("undefined", "null")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None

    note = data.get("note", {})
    detail = note.get("noteDetailMap", {}).get(note_id, {})
    note_data = detail.get("note", {})

    return note_data if note_data else None


def _fetch_note_data_browser(url: str, note_id: str) -> dict:
    """浏览器方案：Playwright 持久化 Profile

    - 持久化 cookies：登录一次，跨次复用
    - JS 自然执行，签名/验证由浏览器完成
    """
    from playwright.sync_api import sync_playwright

    profile_dir = _get_profile_dir()
    result = {}

    def _on_response(response):
        result.setdefault("all_urls", []).append(response.url)
        if response.request.resource_type == "document":
            try:
                result["html"] = response.text()
                result["final_url"] = response.url
            except Exception:
                pass

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            profile_dir,
            headless=True,
            user_agent=HEADERS["User-Agent"],
            viewport={"width": 1920, "height": 1080},
            locale="zh-CN",
        )
        page = context.new_page()
        page.on("response", _on_response)

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(3000)
        except Exception as e:
            if "html" not in result:
                context.close()
                raise RuntimeError(f"浏览器请求失败: {e}")

        if "html" not in result:
            result["html"] = page.content()
            result["final_url"] = page.url

        context.close()

    html = result.get("html", "")
    final_url = result.get("final_url", "")
    all_urls = result.get("all_urls", [])

    if not html:
        raise RuntimeError("浏览器未获取到页面内容")

    _check_error_page(final_url, all_urls, html)

    match = re.search(
        r'window\.__INITIAL_STATE__\s*=\s*({.*?})\s*</script>',
        html, re.DOTALL
    )
    if not match:
        raise RuntimeError("页面结构异常，未找到笔记数据")

    raw = match.group(1).replace("undefined", "null")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"数据解析失败: {e}")

    note = data.get("note", {})
    detail = note.get("noteDetailMap", {}).get(note_id, {})
    note_data = detail.get("note", {})

    if not note_data:
        raise RuntimeError(
            f"未找到笔记 {note_id} 的数据。\n"
            f"可能原因：链接已过期、笔记已删除/私密、或需要登录。\n"
            f"如需登录，请运行: python -m platforms.xiaohongshu login\n"
            f"或从小红书 App 重新复制分享链接后重试。"
        )

    return note_data


def _get_profile_dir() -> str:
    """持久化浏览器 Profile 目录"""
    dirpath = os.path.join(os.path.expanduser("~"), ".video_dl_xhs_profile")
    os.makedirs(dirpath, exist_ok=True)
    return dirpath


def _is_error_page(url: str) -> bool:
    """检测 URL 是否为错误页面（仅判断路径，排除 /api/ 反爬接口）"""
    path = urlparse(url).path
    if "/404" in path:
        return True
    if "/sec/" in path and not path.startswith("/api/"):
        return True
    return False


def _check_error_page(final_url: str, all_urls: list, html: str):
    """检测重定向链中的错误页面并抛出友好错误

    小红书过期链接的典型重定向链：
    1. /404/sec_xxx?error_code=300031...  (302)
    2. /discovery/item/xxx                (302)
    3. /explore                           (200, 首页)

    仅看最终 URL (/explore) 会漏掉中间的 404，必须扫描全链。
    """
    # 1. 检查重定向链中是否有 404 / sec 页面（排除 /api/ 反爬接口）
    for u in all_urls:
        path = urlparse(u).path
        is_error = "/404" in path or ("/sec/" in path and not path.startswith("/api/"))
        if is_error:
            parsed = urlparse(u)
            params = parse_qs(parsed.query)

            # 兼容 snake_case 和 camelCase 参数名
            error_msg = unquote(params.get("error_msg", [""])[0])
            error_code = (
                params.get("error_code", [""])[0] or
                params.get("errorCode", [""])[0]
            )

            if not error_code:
                redirect = unquote(params.get("redirectPath", [""])[0])
                if redirect:
                    inner = urlparse(redirect)
                    inner_params = parse_qs(inner.query)
                    error_msg = unquote(inner_params.get("error_msg", [""])[0]) or error_msg
                    error_code = (inner_params.get("error_code", [""])[0] or
                                  inner_params.get("errorCode", [""])[0] or error_code)

            hints = {
                "300031": "笔记暂时无法浏览（可能已删除或设为私密）",
                "300011": "触发反爬验证，请稍后重试",
                "-510001": "需要登录才能查看（运行 python -m platforms.xiaohongshu login）",
            }
            hint = hints.get(error_code, "")
            if not error_msg and error_code:
                error_msg = hint or f"服务器返回错误码 {error_code}"

            raise RuntimeError(
                f"笔记不可用 [{error_code}]: {error_msg}\n"
                f"{hint}\n"
                f"建议：先登录小红书账号后重试。\n"
                f"  python -m platforms.xiaohongshu login"
            )

    # 2. 检查最终 URL 路径（排除 /api/ 反爬接口）
    final_path = urlparse(final_url).path
    if "/404" in final_path:
        raise RuntimeError(
            "笔记页面不存在 (404)。可能链接已过期或笔记已删除。\n"
            "建议：从小红书 App 重新复制分享链接后重试。"
        )

    if "/sec/" in final_path and not final_path.startswith("/api/"):
        raise RuntimeError("触发小红书安全验证，请稍后重试。")

    # 3. 检查页面内容中的错误标记
    if "请先登录" in html or ("login" in html.lower() and "/login" in final_url):
        raise RuntimeError(
            "需要登录才能查看该笔记。\n"
            "请运行: python -m platforms.xiaohongshu login"
        )


# ═══════════════════════════════════════════════════════════════
# CLI 入口（python -m platforms.xiaohongshu login）
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "login":
        login()
    else:
        print("用法: python -m platforms.xiaohongshu login")
        print("      登录小红书账号，保存登录态。")

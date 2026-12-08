#!/usr/bin/env python3
"""视频下载器 — 图形界面"""

import sys, os, re, json, threading, urllib.request, tempfile, time
from tkinter import Tk, Toplevel, Frame, Label, Entry, Button, Text, StringVar, BooleanVar, Checkbutton, Listbox, Scrollbar, END, Menu, messagebox, filedialog
from tkinter.ttk import Combobox, Progressbar, Style

# 解决 Windows GBK 编码下 emoji/中文显示
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except:
        pass

# 引入平台模块
from platforms import detect

# 懒加载重型库：GUI 秒开，后台预加载
_yt_dlp = None
_preload_lock = threading.Lock()

def _get_yt_dlp():
    global _yt_dlp
    if _yt_dlp is None:
        import yt_dlp as mod
        _yt_dlp = mod
    return _yt_dlp

# ──────────────────────── 下载逻辑 ────────────────────────

def _format_size(num_bytes: int) -> str:
    """字节数 → 人类可读"""
    if num_bytes >= 1024 * 1024 * 1024:
        return f"{num_bytes / 1024**3:.2f} GB"
    elif num_bytes >= 1024 * 1024:
        return f"{num_bytes / 1024**2:.1f} MB"
    elif num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    else:
        return f"{num_bytes} B"


def _format_duration(seconds: float) -> str:
    """秒数 → 人类可读"""
    if seconds < 60:
        return f"{seconds:.0f}秒"
    elif seconds < 3600:
        m, s = divmod(seconds, 60)
        return f"{int(m)}分{int(s)}秒"
    else:
        h, r = divmod(seconds, 3600)
        m, s = divmod(r, 60)
        return f"{int(h)}时{int(m)}分{int(s)}秒"


def _avg_speed(num_bytes: int, seconds: float) -> str:
    """平均速率"""
    if seconds <= 0:
        return "—"
    bps = num_bytes / seconds
    if bps >= 1024 * 1024:
        return f"{bps / 1024**2:.1f} MB/s"
    elif bps >= 1024:
        return f"{bps / 1024:.0f} KB/s"
    else:
        return f"{bps:.0f} B/s"


def download_video(url: str, output_dir: str, quality: str, log_callback, progress_callback, auto_print: bool = False) -> bool:
    """统一下载入口，自动分发到 B站/抖音

    Returns:
        True 下载成功，False 失败（供批量下载统计成败）
    """
    platform = detect(url)
    log_callback(f"识别平台: {platform}")

    if platform == "bilibili":
        return _download_bilibili(url, output_dir, quality, log_callback, progress_callback)
    elif platform == "douyin":
        return _download_douyin(url, output_dir, quality, log_callback, progress_callback)
    elif platform == "xiaohongshu":
        return _download_xiaohongshu(url, output_dir, quality, log_callback, progress_callback, auto_print)
    elif platform == "smartedu":
        return _download_smartedu(url, output_dir, quality, log_callback, progress_callback)
    return False


def _download_bilibili(url, output_dir, quality, log, prog):
    log("正在获取视频信息...")
    t0 = time.time()

    quality_fmt = {
        "best": "bestvideo+bestaudio/best",
        "1080": "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
        "720": "bestvideo[height<=720]+bestaudio/best[height<=720]",
        "480": "bestvideo[height<=480]+bestaudio/best[height<=480]",
    }

    def _hook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            dl = d.get("downloaded_bytes", 0)
            if total > 0:
                pct = dl / total * 100
                elapsed = time.time() - t0
                speed = dl / elapsed if elapsed > 0 else 0
                eta = (total - dl) / speed if speed > 0 else 0
                status = (
                    f"{_format_size(dl)} / {_format_size(total)}"
                    f"  |  {_avg_speed(dl, elapsed)}"
                    f"  |  剩余 {_format_duration(eta)}"
                )
                prog(pct, status)
        elif d["status"] == "finished":
            prog(100, "处理完成...")

    os.makedirs(output_dir, exist_ok=True)
    opts = {
        "format": quality_fmt.get(quality, quality_fmt["best"]),
        "merge_output_format": "mp4",
        "outtmpl": os.path.join(output_dir, "%(title).100s.%(ext)s"),
        "retries": 3,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 8,  # 8个分片并行下载
        "progress_hooks": [_hook],
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://www.bilibili.com/",
        },
    }

    yt_dlp = _get_yt_dlp()
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filepath = ydl.prepare_filename(info)
        # 合并后可能是 mp4
        base = os.path.splitext(filepath)[0]
        for ext in [".mp4", ".mkv", ".flv"]:
            if os.path.exists(base + ext):
                filepath = base + ext
                break
        elapsed = time.time() - t0
        size = os.path.getsize(filepath) if os.path.exists(filepath) else 0
        log(f"下载完成: {filepath}")
        log(f"  大小: {_format_size(size)}  耗时: {_format_duration(elapsed)}  平均速率: {_avg_speed(size, elapsed)}")
        return True


def _download_douyin(url, output_dir, quality, log, prog):
    log("正在启动浏览器获取视频信息...")
    t0 = time.time()

    # 抖音引擎：patchright 主动触发 API（登录态方案已停用，见 platforms/douyin.py）
    from platforms.douyin import _fetch_video_info
    try:
        video_info = _fetch_video_info(url)
    except Exception as e:
        log(f"获取视频信息失败: {e}")
        prog(0)
        return False
    log(f"视频信息获取完成，耗时 {time.time()-t0:.1f}s")

    bit_rates = video_info.get("bit_rate", [])
    images = video_info.get("images") or []

    # 图文帖分支：没有视频流但有 images 数组，走图片批量下载
    if not bit_rates and images:
        desc = video_info.get("desc", "douyin")
        from platforms.douyin import _sanitize_title, _download_images
        title = _sanitize_title(desc)
        log(f"检测到图文帖: {title}（共 {len(images)} 张图片）")
        folder = _download_images(images, title, output_dir, log=log, prog=prog)
        log(f"下载完成: {folder}（{len(images)} 张图片）")
        prog(100)
        return True

    if not bit_rates:
        log("未找到视频流或图片，请检查链接")
        prog(0)
        return False

    qi = {"best": 0, "1080": 0, "720": 1, "480": 2}.get(quality, 0)
    selected = bit_rates[min(qi, len(bit_rates) - 1)]
    play_addr = selected.get("play_addr", {})
    url_list = play_addr.get("url_list", [])
    if not url_list:
        log("未找到下载地址")
        return False

    video_url = url_list[0].replace("\\u0026", "&")
    desc = video_info.get("desc", "douyin")
    from platforms.douyin import _sanitize_title
    title = _sanitize_title(desc)
    duration = video_info.get("duration", 0)
    bitrate = selected.get("bit_rate", 0)
    log(f"标题: {title}  时长: {duration/1000:.0f}s  码率: {bitrate/1000:.0f}kbps")

    # 下载
    os.makedirs(output_dir, exist_ok=True)
    filepath = os.path.join(output_dir, f"{title}.mp4")
    c = 1
    while os.path.exists(filepath):
        filepath = os.path.join(output_dir, f"{title}_{c}.mp4"); c += 1

    log("正在下载...")

    # 免费视频 CDN 无需 cookies（登录态方案已停用）
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://www.douyin.com/",
    }

    req = urllib.request.Request(video_url, headers=headers)

    with urllib.request.urlopen(req) as resp:
        total_size = int(resp.headers.get("Content-Length", 0))
        downloaded = 0
        chunk_size = 256 * 1024  # 256KB 缓冲区，回调频率 ~40/s

        with open(filepath, "wb") as f:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if total_size > 0:
                    pct = min(downloaded / total_size * 100, 99.9)
                    elapsed = time.time() - t0
                    speed = downloaded / elapsed if elapsed > 0 else 0
                    eta = (total_size - downloaded) / speed if speed > 0 else 0
                    status = (
                        f"{_format_size(downloaded)} / {_format_size(total_size)}"
                        f"  |  {_avg_speed(downloaded, elapsed)}"
                        f"  |  剩余 {_format_duration(eta)}"
                    )
                    prog(pct, status)

    prog(100)
    elapsed = time.time() - t0
    size = os.path.getsize(filepath) if os.path.exists(filepath) else 0
    log(f"下载完成: {filepath}")
    log(f"  大小: {_format_size(size)}  耗时: {_format_duration(elapsed)}  平均速率: {_avg_speed(size, elapsed)}")
    return True


def _download_xiaohongshu(url, output_dir, quality, log, prog, auto_print=False):
    """下载小红书笔记中的所有图片 — 浏览器增强方案"""
    import requests as req
    from platforms import xiaohongshu as xhs

    # 提取笔记ID
    try:
        note_id = xhs._extract_note_id(url)
    except ValueError as e:
        log(f"错误: {e}")
        prog(0)
        return False
    log(f"笔记ID: {note_id}")

    # 获取笔记数据（HTTP → 浏览器自动降级）
    log("正在获取笔记信息...")
    try:
        note_data = xhs.fetch_note_data(url, note_id)
    except Exception as e:
        log(f"获取失败: {e}")
        prog(0)
        return False

    title = note_data.get("title", "未命名")
    img_list = note_data.get("imageList", [])

    if not img_list:
        log("该笔记没有图片（可能是视频笔记）")
        prog(0)
        return False

    log(f"标题: {title}")
    log(f"图片: {len(img_list)} 张")

    # 创建子目录
    safe_title = re.sub(r'[\\/:*?"<>|#\[\]]', '', title)[:30].strip() or note_id[-8:]
    save_dir = os.path.join(output_dir, f"小红书_{safe_title}")
    os.makedirs(save_dir, exist_ok=True)
    log(f"保存到: {save_dir}")

    img_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://www.xiaohongshu.com/",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }

    t0 = time.time()
    total_size = 0
    downloaded = 0

    for i, img in enumerate(img_list):
        img_url = img.get("urlDefault", "") or img.get("url", "")
        if not img_url:
            log(f"  [{i+1}/{len(img_list)}] 跳过：无可用URL")
            continue

        width = img.get("width", "?")
        height = img.get("height", "?")
        filename = f"{i+1:02d}_{width}x{height}.jpg"
        filepath = os.path.join(save_dir, filename)

        try:
            r = req.get(img_url, headers=img_headers, timeout=60)
            r.raise_for_status()
            with open(filepath, "wb") as f:
                f.write(r.content)
            size_kb = len(r.content) / 1024
            total_size += len(r.content)
            downloaded += 1
            log(f"  [{i+1}/{len(img_list)}] {filename}  ✓ {size_kb:.0f}KB")
            prog((i + 1) / len(img_list) * 100)
        except Exception as e:
            log(f"  [{i+1}/{len(img_list)}] ✗ {e}")

        time.sleep(0.5)

    elapsed = time.time() - t0
    log(f"下载完成: {downloaded}/{len(img_list)} 张")
    log(f"  总大小: {_format_size(total_size)}  耗时: {_format_duration(elapsed)}")

    # 自动合并为 PDF
    pdf_file = None
    try:
        from platforms.xiaohongshu import _images_to_pdf
        pdf_path = os.path.join(output_dir, f"小红书_{safe_title}.pdf")
        pdf_file = _images_to_pdf(save_dir, pdf_path)
        if pdf_file:
            pdf_size = os.path.getsize(pdf_file)
            log(f"  已生成 PDF: {_format_size(pdf_size)}")
    except Exception as e:
        log(f"  PDF 生成失败: {e}")

    # 自动打印（勾选后才生效）
    if auto_print and pdf_file:
        log(f"  正在发送到打印机: {xhs.PRINTER_NAME}")
        try:
            xhs.print_pdf(pdf_file)
            log("  打印任务已发送 ✓（如未出纸，检查打印机电源和 Wi-Fi）")
        except Exception as e:
            log(f"  打印失败: {e}")

    prog(100)
    return True


def _download_smartedu(url, output_dir, quality, log, prog):
    """下载国家中小学智慧教育平台视频 — 纯 HTTP 方案（详见 platforms/smartedu.py）"""
    from platforms import smartedu
    log("正在获取视频信息...")
    t0 = time.time()
    try:
        filepath = smartedu.download(
            url, output_dir, quality, progress_cb=prog, log_cb=log)
    except Exception as e:
        log(f"下载失败: {e}")
        prog(0)
        return False
    size = os.path.getsize(filepath) if os.path.exists(filepath) else 0
    elapsed = time.time() - t0
    log(f"下载完成: {filepath}")
    log(f"  大小: {_format_size(size)}  耗时: {_format_duration(elapsed)}  "
        f"平均速率: {_avg_speed(size, elapsed)}")
    prog(100)
    return True


class SeriesWindow:
    """智慧教育平台「系列视频」批量下载窗口（勾选后统一下载）"""

    def __init__(self, master, series, output_dir, quality):
        from platforms import smartedu
        self.smartedu = smartedu
        self.master = master
        self.series = series
        self.output_dir = output_dir
        self.win = Toplevel(master)
        self.win.title(f"系列视频 - {series['folder']}（{len(series['videos'])} 个）")
        self.win.geometry("620x560")
        self.win.minsize(520, 440)
        self.win.configure(bg="#f5f6fa")

        self.accent = "#6c5ce7"
        self.card_bg = "#ffffff"
        self.sub = "#636e72"

        header = Frame(self.win, bg="#f5f6fa", pady=10)
        header.pack(fill="x")
        Label(header, text=f"「{series['folder']}」系列视频清单",
              font=("Microsoft YaHei", 13, "bold"), fg=self.accent, bg="#f5f6fa").pack()
        Label(header, text="勾选要下载的视频（默认全选，可 Ctrl/Shift 多选）",
              font=("Microsoft YaHei", 9), fg=self.sub, bg="#f5f6fa").pack()

        # 清单列表
        list_frame = Frame(self.win, bg="#f5f6fa")
        list_frame.pack(fill="both", expand=True, padx=20, pady=(5, 8))
        self.lb = Listbox(list_frame, selectmode="extended", font=("Microsoft YaHei", 10),
                          activestyle="dotbox", relief="solid", borderwidth=1)
        self.lb.pack(side="left", fill="both", expand=True)
        sb = Scrollbar(list_frame, command=self.lb.yview)
        sb.pack(side="right", fill="y")
        self.lb.configure(yscrollcommand=sb.set)

        for i, v in enumerate(series["videos"], 1):
            self.lb.insert(END, f"{i:2d}. {v['title']}")
            self.lb.selection_set(i - 1)  # 默认全选

        # 按钮行
        btns = Frame(self.win, bg="#f5f6fa")
        btns.pack(fill="x", padx=20)
        Button(btns, text="全选", command=self._select_all,
               bg="white", fg=self.accent, borderwidth=1, padx=10,
               font=("Microsoft YaHei", 9), cursor="hand2").pack(side="left")
        Button(btns, text="反选", command=self._invert,
               bg="white", fg=self.accent, borderwidth=1, padx=10,
               font=("Microsoft YaHei", 9), cursor="hand2").pack(side="left", padx=6)

        Label(btns, text="画质", font=("Microsoft YaHei", 9),
              fg="#2d3436", bg="#f5f6fa").pack(side="left", padx=(18, 4))
        self.quality_var = StringVar(value=quality)
        from tkinter.ttk import Combobox
        Combobox(btns, textvariable=self.quality_var, state="readonly", width=10,
                 values=["best（最佳）", "1080（全高清）", "720（高清）", "480（标清）"]).pack(side="left")

        self.dl_btn = Button(btns, text="下载所选", command=self._start,
                             bg=self.accent, fg="white", borderwidth=0, padx=14,
                             font=("Microsoft YaHei", 10, "bold"), cursor="hand2")
        self.dl_btn.pack(side="right")

        # 进度
        from tkinter.ttk import Progressbar
        self.progress = Progressbar(self.win, mode="determinate")
        self.progress.pack(fill="x", padx=20, pady=(10, 0))
        self.progress_info = Label(self.win, text="", font=("Consolas", 9),
                                   fg=self.sub, bg="#f5f6fa")
        self.progress_info.pack(fill="x", padx=20, pady=(2, 0))

        # 日志
        self.log_area = Text(self.win, font=("Consolas", 9), height=8,
                             bg="#2d3436", fg="#dfe6e9", relief="flat",
                             borderwidth=0, padx=12, pady=8)
        self.log_area.pack(fill="both", padx=20, pady=(8, 15))
        self.log_area.insert("end", f"保存到: {os.path.join(output_dir, series['folder'])}\n")
        self.log_area.configure(state="disabled")

    # ── 列表操作 ──

    def _select_all(self):
        self.lb.selection_set(0, END)

    def _invert(self):
        for i in range(self.lb.size()):
            if self.lb.selection_includes(i):
                self.lb.selection_clear(i)
            else:
                self.lb.selection_set(i)

    def _start(self):
        sel = list(self.lb.curselection())
        if not sel:
            messagebox.showinfo("提示", "请先勾选要下载的视频", parent=self.win)
            return
        urls = [self.series["videos"][i]["url"] for i in sel]
        quality_raw = self.quality_var.get()
        quality = quality_raw.split("（")[0] if "（" in quality_raw else "best"
        self.dl_btn.configure(state="disabled", text="下载中...")
        self.progress["value"] = 0
        threading.Thread(target=self._run, args=(urls, quality), daemon=True).start()

    def _run(self, urls, quality):
        try:
            self.smartedu.download_many(
                urls, self.output_dir, quality,
                folder=self.series["folder"],
                progress_cb=self._progress_threadsafe,
                log_cb=self._log_threadsafe)
            self.win.after(0, lambda: self._log("—— 批量完成 ——"))
        except Exception as e:
            self.win.after(0, lambda: self._log(f"错误: {e}"))
        finally:
            self.win.after(0, lambda: self.dl_btn.configure(state="normal", text="下载所选"))

    def _log(self, msg):
        self.log_area.configure(state="normal")
        self.log_area.insert("end", msg + "\n")
        self.log_area.see("end")
        self.log_area.configure(state="disabled")

    def _log_threadsafe(self, msg):
        self.win.after(0, lambda: self._log(msg))

    def _progress_threadsafe(self, pct, status_text=None):
        def _update():
            self.progress.configure(value=pct)
            if status_text:
                self.progress_info.configure(text=status_text)
        self.win.after(0, _update)


# ──────────────────────── 图形界面 ────────────────────────

class App:
    def __init__(self, root):
        self.root = root
        root.title("下载器 - B站/抖音/小红书/智慧教育")
        root.geometry("660x580")
        root.minsize(540, 500)

        # 配色
        self.bg = "#f5f6fa"
        self.card_bg = "#ffffff"
        self.accent = "#6c5ce7"
        self.text = "#2d3436"
        self.sub = "#636e72"

        root.configure(bg=self.bg)

        self._build_ui()

        # 后台预加载 yt_dlp，GUI 已显示，用户无感知
        threading.Thread(target=self._preload, daemon=True).start()

    def _preload(self):
        """后台静默导入重型库"""
        try:
            _get_yt_dlp()
        except Exception:
            pass  # 预加载失败也无所谓，下载时再试

    def _build_ui(self):
        # ── 标题栏 ──
        header = Frame(self.root, bg=self.bg, pady=15)
        header.pack(fill="x")
        Label(header, text="下载器", font=("Microsoft YaHei", 18, "bold"),
              fg=self.accent, bg=self.bg).pack()
        Label(header, text="支持 B站 · 抖音 · 小红书 · 智慧教育平台  |  无水印 · 最高画质  |  支持多链接批量",
              font=("Microsoft YaHei", 9), fg=self.sub, bg=self.bg).pack()

        # ── 输入卡片 ──
        card = Frame(self.root, bg=self.card_bg, padx=20, pady=15)
        card.pack(fill="x", padx=25, pady=(5, 10))

        # URL 输入（多行：每行一个链接，整段分享文案也能自动拆）
        Label(card, text="视频链接（每行一个，一次可下多个）", font=("Microsoft YaHei", 10),
              fg=self.text, bg=self.card_bg, anchor="w").pack(fill="x")
        url_frame = Frame(card, bg=self.card_bg)
        url_frame.pack(fill="x", pady=(5, 12))
        text_wrap = Frame(url_frame, bg=self.card_bg)
        text_wrap.pack(side="left", fill="x", expand=True)
        self.url_entry = Text(text_wrap, font=("Consolas", 10), height=4, width=1,
                              relief="solid", borderwidth=1, wrap="char",
                              undo=True, padx=6, pady=4)
        self.url_entry.pack(side="left", fill="both", expand=True)
        url_sb = Scrollbar(text_wrap, command=self.url_entry.yview)
        url_sb.pack(side="right", fill="y")
        self.url_entry.configure(yscrollcommand=url_sb.set)
        # 右键弹出菜单（粘贴 / 复制 / 剪切 / 全选）
        self.url_entry.bind("<Button-3>", self._show_entry_menu)
        Button(url_frame, text="粘贴", command=self._paste,
               bg=self.accent, fg="white", borderwidth=0, padx=12,
               font=("Microsoft YaHei", 9), cursor="hand2").pack(
                   side="left", padx=(8, 0), anchor="n")

        # 画质 & 目录 同一行
        row = Frame(card, bg=self.card_bg)
        row.pack(fill="x", pady=(0, 5))

        Label(row, text="画质", font=("Microsoft YaHei", 10),
              fg=self.text, bg=self.card_bg).pack(side="left")
        self.quality_var = quality_var = StringVar(value="best")
        qualities = ["best（最佳）", "1080（全高清）", "720（高清）", "480（标清）"]
        Combobox(row, textvariable=quality_var, values=qualities,
                 state="readonly", width=14).pack(side="left", padx=8)

        Label(row, text="保存到", font=("Microsoft YaHei", 10),
              fg=self.text, bg=self.card_bg).pack(side="left", padx=(15, 0))
        self.output_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        self.dir_label = Label(row, text=self._short_path(self.output_dir),
                               font=("Consolas", 9), fg=self.sub, bg=self.card_bg)
        self.dir_label.pack(side="left", padx=5)
        Button(row, text="更改", command=self._pick_dir,
               bg="white", fg=self.accent, borderwidth=1, padx=8,
               font=("Microsoft YaHei", 8), cursor="hand2").pack(side="left", padx=8)

        # 自动打印勾选框（默认关，仅对小红书 PDF 生效）
        self.auto_print_var = BooleanVar(value=False)
        Checkbutton(card, text="下载后自动打印（小红书 PDF → 小米打印机 Wi-Fi）",
                    variable=self.auto_print_var,
                    bg=self.card_bg, fg=self.sub, selectcolor=self.card_bg,
                    activebackground=self.card_bg, activeforeground=self.text,
                    font=("Microsoft YaHei", 9), anchor="w",
                    cursor="hand2").pack(fill="x", pady=(6, 0))

        # 下载按钮（智慧教育平台链接多一个「列出系列」）
        btn_row = Frame(card, bg=self.card_bg)
        btn_row.pack(pady=(12, 0))
        self.series_btn = Button(btn_row, text="列出系列", command=self._list_series,
                                 bg="white", fg=self.accent, borderwidth=1,
                                 font=("Microsoft YaHei", 10), padx=14, pady=6,
                                 cursor="hand2")
        self.series_btn.pack(side="left", padx=(0, 10))
        self.dl_btn = Button(btn_row, text="开始下载", command=self._start_download,
                             bg=self.accent, fg="white", borderwidth=0,
                             font=("Microsoft YaHei", 11, "bold"),
                             padx=24, pady=8, cursor="hand2")
        self.dl_btn.pack(side="left")

        # ── 进度条 ──
        self.progress = Progressbar(self.root, mode="determinate", length=570)
        self.progress.pack(padx=25, pady=(10, 0))

        # ── 进度数据（速率 / 大小 / 剩余时间）──
        self.progress_info = Label(self.root, text="",
                                   font=("Consolas", 9), fg=self.sub, bg=self.bg)
        self.progress_info.pack(padx=25, pady=(3, 0))

        # ── 日志区 ──
        self.log_area = Text(self.root, font=("Consolas", 9), height=10,
                             bg="#2d3436", fg="#dfe6e9", relief="flat",
                             borderwidth=0, padx=12, pady=10)
        self.log_area.pack(fill="both", expand=True, padx=25, pady=(10, 15))
        self.log_area.insert("end", "就绪，请粘贴视频链接。\n")
        self.log_area.configure(state="disabled")

    # ── 按钮回调 ──

    def _paste(self):
        """把剪贴板里的全部链接追加进输入框（去重、保序）"""
        try:
            text = self.root.clipboard_get()
        except Exception:
            return
        urls = self._extract_urls(text)
        if not urls:
            return
        merged = self._extract_urls(self._input_text())
        for u in urls:
            if u not in merged:
                merged.append(u)
        self.url_entry.delete("1.0", "end")
        self.url_entry.insert("1.0", "\n".join(merged))
        self.url_entry.see("end")

    def _clear_input(self):
        self.url_entry.delete("1.0", "end")

    def _input_text(self) -> str:
        """读取输入框全文（多行 Text）"""
        return self.url_entry.get("1.0", "end").strip()

    def _show_entry_menu(self, event):
        """输入框右键菜单：粘贴（智能提取，可多条）/ 复制 / 剪切 / 全选 / 清空"""
        menu = Menu(self.root, tearoff=0)
        menu.add_command(label="粘贴（智能提取，可多条）", command=self._paste)
        menu.add_command(label="复制", command=lambda: self._entry_op("Copy"))
        menu.add_command(label="剪切", command=lambda: self._entry_op("Cut"))
        menu.add_separator()
        menu.add_command(label="全选", command=self._entry_select_all)
        menu.add_command(label="清空", command=self._clear_input)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _entry_op(self, op: str):
        """对输入框执行标准剪贴板操作（<<Copy>>/<<Cut>> 虚拟事件，空选区自动忽略）"""
        try:
            self.url_entry.event_generate(f"<<{op}>>")
        except Exception:
            pass

    def _entry_select_all(self):
        self.url_entry.focus_set()
        try:
            self.url_entry.tag_add("sel", "1.0", "end-1c")
            self.url_entry.mark_set("insert", "1.0")
        except Exception:
            self.url_entry.select_range(0, "end")

    @staticmethod
    def _extract_urls(text: str) -> list:
        """从多行文本 / 整段分享文案里提取全部链接（去重、保序）

        兼容三种输入：一行一个链接、一行多个链接、整段分享文案混排。
        """
        if not text:
            return []
        url_re = re.compile(r'https?://[^\s<>"\'，。；、！）】》」』]+')
        found = []
        for raw in url_re.findall(text):
            # 去掉紧跟在链接后面的中英文标点
            u = re.sub(r'[,，。；;、!！?？)）】》」』"\'\.]+$', '', raw)
            if u and u not in found:
                found.append(u)
        if found:
            return found
        # 兜底：用户没写 http(s) 前缀时按空白切分
        out = []
        for token in text.split():
            token = token.strip()
            if token and token not in out:
                out.append(token)
        return out

    def _list_series(self):
        """列出智慧教育平台系列视频，弹出批量勾选下载窗口（取输入框里第一个智慧教育链接）"""
        urls = self._extract_urls(self._input_text())
        if not urls:
            messagebox.showwarning("提示", "请先输入视频链接")
            return
        url = None
        for u in urls:
            try:
                if detect(u) == "smartedu":
                    url = u
                    break
            except ValueError:
                continue
        if not url:
            messagebox.showinfo("提示", "「列出系列」仅支持国家中小学智慧教育平台链接", parent=self.root)
            return

        self.series_btn.configure(state="disabled", text="获取中...")
        self._log(f"正在获取系列清单: {url[:80]}...")

        def _fetch():
            try:
                from platforms import smartedu
                series = smartedu.fetch_series(url)
            except Exception as e:
                self.root.after(0, lambda: self._log(f"获取系列失败: {e}"))
                self.root.after(0, self._reset_series_btn)
                return
            quality_raw = self.quality_var.get()
            quality = quality_raw.split("（")[0] if "（" in quality_raw else "best"
            self.root.after(0, self._reset_series_btn)
            self.root.after(0, lambda: self._log(
                f"系列: {series['folder']}  共 {len(series['videos'])} 个视频"))
            self.root.after(0, lambda: SeriesWindow(
                self.root, series, self.output_dir, quality))

        threading.Thread(target=_fetch, daemon=True).start()

    def _reset_series_btn(self):
        self.series_btn.configure(state="normal", text="列出系列")

    def _pick_dir(self):
        d = filedialog.askdirectory(title="选择保存目录", initialdir=self.output_dir)
        if d:
            self.output_dir = d
            self.dir_label.configure(text=self._short_path(d))

    def _start_download(self):
        urls = self._extract_urls(self._input_text())
        if not urls:
            messagebox.showwarning("提示", "请先输入视频链接（每行一个，可多行）")
            return

        # 逐条校验平台：不支持的跳过并在日志里说明，不影响其余链接
        supported, skipped = [], []
        for u in urls:
            try:
                detect(u)
                supported.append(u)
            except ValueError:
                skipped.append(u)

        if skipped:
            self._log(f"跳过 {len(skipped)} 个不支持的链接（仅支持 B站/抖音/小红书/智慧教育）:")
            for u in skipped[:5]:
                self._log(f"  · {u[:80]}")
            if len(skipped) > 5:
                self._log(f"  · …… 另外 {len(skipped) - 5} 个未列出")

        if not supported:
            messagebox.showerror("不支持", "仅支持 B站、抖音、小红书、国家中小学智慧教育平台链接")
            return

        quality_raw = self.quality_var.get()
        quality = quality_raw.split("（")[0] if "（" in quality_raw else "best"
        auto_print = self.auto_print_var.get()

        self.dl_btn.configure(state="disabled", text=f"下载中 0/{len(supported)}")
        self.series_btn.configure(state="disabled")
        self.progress["value"] = 0
        self.progress_info.configure(text="")
        self._log(f"即将下载 {len(supported)} 个链接  画质: {quality_raw}  目录: {self.output_dir}")

        threading.Thread(
            target=self._run_batch, args=(supported, quality, auto_print),
            daemon=True
        ).start()

    def _run_batch(self, urls, quality, auto_print=False):
        """顺序逐个下载（不并发：抖音每条都要起 Chromium，串行最稳）"""
        total = len(urls)
        ok = fail = 0
        try:
            for idx, url in enumerate(urls, 1):
                self.root.after(0, lambda i=idx: self.dl_btn.configure(
                    state="disabled", text=f"下载中 {i}/{total}"))
                self.root.after(0, lambda i=idx, u=url: self._log(
                    f"—— [{i}/{total}] 开始: {u[:90]}"))

                def _prog(pct, status_text=None, _idx=idx):
                    # 单条进度 → 整批进度（第 _idx 条只占整批的 1/total）
                    pct = min(max(float(pct or 0), 0.0), 100.0)
                    overall = ((_idx - 1) + pct / 100.0) / total * 100
                    self._progress_threadsafe(overall, status_text,
                                              prefix=f"[{_idx}/{total}] ")

                success = False
                try:
                    success = bool(download_video(
                        url, self.output_dir, quality,
                        log_callback=self._log_threadsafe,
                        progress_callback=_prog,
                        auto_print=auto_print,
                    ))
                except Exception as e:
                    self.root.after(0, lambda i=idx, err=e: self._log(
                        f"  ✗ [{i}/{total}] 异常: {err}"))

                if success:
                    ok += 1
                else:
                    fail += 1
                    self.root.after(0, lambda i=idx, u=url: self._log(
                        f"  ✗ [{i}/{total}] 失败: {u[:70]}"))
        finally:
            self.root.after(0, lambda: self._log(
                f"—— 批量完成: 成功 {ok} / 共 {total}，失败 {fail} ——"))
            self.root.after(0, self._reset_ui)

    def _reset_ui(self):
        self.dl_btn.configure(state="normal", text="开始下载")
        self.series_btn.configure(state="normal")
        self.progress["value"] = 0
        self.progress_info.configure(text="")

    # ── 线程安全回调 ──

    def _log(self, msg):
        self.log_area.configure(state="normal")
        self.log_area.insert("end", msg + "\n")
        self.log_area.see("end")
        self.log_area.configure(state="disabled")

    def _log_threadsafe(self, msg):
        self.root.after(0, lambda: self._log(msg))

    def _progress_threadsafe(self, pct, status_text=None, prefix=""):
        def _update():
            self.progress.configure(value=pct)
            if status_text:
                self.progress_info.configure(text=prefix + status_text)
        self.root.after(0, _update)

    @staticmethod
    def _short_path(path, max_len=30):
        if len(path) > max_len:
            return path[:max_len-3] + "..."
        return path


def main():
    root = Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

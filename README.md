# 视频下载器

一个面向 Windows 的 Python 工具，用于把支持平台的公开视频或图文笔记保存到本地。用图形界面可以一次粘贴多条分享链接，用命令行可以指定输出目录和画质。

## 主要功能

| 平台 | 支持的内容 | 输出 |
| --- | --- | --- |
| 哔哩哔哩 | 普通视频，支持常见视频链接和 `b23.tv` 短链接 | 视频文件，音视频分开时用 FFmpeg 合并 |
| 抖音 | 公开视频、图文帖，支持分享短链接 | 视频保存为 MP4，图文保存到独立图片目录 |
| 小红书 | 图片笔记，支持 `xhslink.com` 短链接 | 图片目录，并尝试按文件名顺序合成 PDF |
| 国家中小学智慧教育平台 | 可识别的课程视频详情页、相关推荐列表 | 单条视频保存为 MP4，批量下载归入系列子目录 |

GUI 会从分享文案提取链接、去重并按顺序处理，日志逐条记录成败。智慧教育的「列出系列」来自平台的相关推荐，清单可能不完整。抖音画质选项按平台返回的码率档位选择，实际分辨率取决于源视频。

当前主程序支持表中的四个平台。小红书只处理图片笔记，B 站大会员专享内容和抖音付费完整视频未接入。请保存你有权下载和使用的内容。

## 安装

1. 安装 Windows 版 Python 3.10 或更高版本，确保 `python --version` 和 `python -m tkinter` 可用。
2. 从 FFmpeg 下载页获取 Windows 构建，将其 `bin` 目录加入 PATH，用 `ffmpeg -version` 检查。B 站音视频合流和智慧教育下载需要 FFmpeg。 [FFmpeg 下载](https://ffmpeg.org/download.html)
3. 在项目根目录执行以下命令。Playwright 的 Chromium 用于小红书浏览器回退，Patchright 的 Chromium 用于抖音。

```powershell
python -m pip install -r requirements.txt
python -m patchright install chromium
python -m playwright install chromium
```

也可以在项目根目录运行 `.\setup.bat` 安装 Python 依赖和两套 Chromium。该脚本会尝试安装可选的 aria2，供 B 站命令行下载使用。FFmpeg 需要单独配置。电脑上有多个 Python 时，使用上述 `python -m pip` 命令可让依赖与启动时的解释器一致。

## 使用

### 图形界面

从项目根目录运行 `python gui.py`，或双击 `启动.bat`。粘贴链接或整段分享文案，选择画质和保存目录，再点「开始下载」。GUI 默认保存到当前用户的 Downloads 目录。

处理智慧教育课程时，可先点「列出系列」，再勾选清单中的视频下载。小红书会先尝试直接读取页面，必要时用 Chromium 打开。若页面要求登录，可在项目根目录运行 `python -m platforms.xiaohongshu login`，在打开的浏览器里完成登录。

### 命令行

```powershell
python video_dl.py --help
python video_dl.py "<分享链接>" -o ".\downloads" -q 720
python video_dl.py --list "<智慧教育课程详情页链接>"
python video_dl.py --all "<智慧教育课程详情页链接>"
```

把尖括号及其中的文字替换为实际链接。CLI 默认保存到当前工作目录下的 `downloads`。画质可选 `best`、`1080`、`720`、`480`，图片笔记忽略画质参数。`--list`、`--all` 仅用于智慧教育。填写包含 `contentId` 的完整课程详情页链接，并保留原链接中的 `library_id`，以便工具查询相关推荐。

### 可选的小红书 PDF 自动打印

普通 PDF 合成只需要 Pillow。要使用 GUI 中的自动打印，下载 SumatraPDF 便携版，把可执行文件放到项目根目录并命名为 `SumatraPDF.exe`，再把 `platforms/xiaohongshu.py` 中的 `PRINTER_NAME` 设为 Windows 中显示的完整打印机名称。配置完成后，在 GUI 中勾选自动打印。 [SumatraPDF 下载](https://www.sumatrapdfreader.org/download-free-pdf-viewer)

## 输入与输出示例

下列链接为格式示例，运行时请替换为实际分享链接。文件名取决于平台返回的标题。假设输出目录选为 `downloads`：

| 输入 | 预期输出示例 |
| --- | --- |
| 一条 B 站普通视频链接 `https://www.bilibili.com/video/<BV号>` | `downloads/视频标题.mp4` |
| 一条抖音图文链接 `https://www.douyin.com/note/<作品ID>` | `downloads/图文标题/1.jpg` 等图片 |
| 一条小红书笔记短链 `https://xhslink.com/o/<短链码>` | `downloads/小红书_笔记标题/` 和合成成功时的 `downloads/小红书_笔记标题.pdf` |
| 智慧教育课程详情 URL，配合 `--all` | `downloads/系列标题/课程标题.mp4` 等视频 |

## 许可证

本项目源代码采用 [MIT License](LICENSE)。FFmpeg 和 SumatraPDF 等外部工具按各自的许可证分发。

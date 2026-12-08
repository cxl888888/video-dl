#!/usr/bin/env python3
"""无水印下载 — 支持 B站 / 抖音 / 小红书 / 国家中小学智慧教育平台

用法:
    python video_dl.py <链接>

示例:
    python video_dl.py "https://www.bilibili.com/video/BV1ETMw6REA4"
    python video_dl.py "https://v.douyin.com/xxxxx/"
    python video_dl.py "https://www.xiaohongshu.com/discovery/item/xxxxx"
    python video_dl.py "https://basic.smartedu.cn/sedu/detail?contentType=assets_video&contentId=xxxx"

可选参数:
    -o, --output <目录>   保存目录（默认 ./downloads）
    -q, --quality <画质>  best / 1080 / 720 / 480（默认 best，小红书忽略此参数）
    --list                列出该视频所在系列的全部视频（仅智慧教育平台）
    --all                 下载整个系列（仅智慧教育平台，存到系列名子目录）
"""

import sys
import os
import argparse

# Windows 终端 GBK → UTF-8
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from platforms import detect
from platforms import bilibili, douyin, xiaohongshu, smartedu


def main():
    parser = argparse.ArgumentParser(
        description="无水印下载 — B站 / 抖音 / 小红书 / 国家中小学智慧教育平台",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python video_dl.py "https://www.bilibili.com/video/BV1ETMw6REA4"
  python video_dl.py "https://v.douyin.com/xxxxx/"
  python video_dl.py -o ./videos -q 720 "https://..."
        """,
    )
    parser.add_argument("url", nargs="?", help="视频链接")
    parser.add_argument("-o", "--output", default="./downloads", help="保存目录（默认 ./downloads）")
    parser.add_argument("-q", "--quality", default="best",
                        choices=["best", "1080", "720", "480"],
                        help="最高画质限制（默认 best）")
    parser.add_argument("--list", action="store_true",
                        help="列出该视频所在系列的全部视频（仅智慧教育平台）")
    parser.add_argument("--all", action="store_true",
                        help="下载整个系列（仅智慧教育平台，存到系列名子目录）")
    args = parser.parse_args()

    if not args.url:
        parser.print_help()
        sys.exit(1)

    try:
        platform = detect(args.url)
    except ValueError as e:
        print(f"  {e}", file=sys.stderr)
        sys.exit(1)

    print(f"  平台: {platform}")
    print(f"  画质: {args.quality}  目录: {args.output}")
    print()

    try:
        if platform == "smartedu" and (args.list or args.all):
            series = smartedu.fetch_series(args.url)
            print(f"  系列: {series['folder']}  共 {len(series['videos'])} 个视频")
            if args.list:
                for i, v in enumerate(series["videos"], 1):
                    print(f"    {i:2d}. {v['title']}  ({v['content_id']})")
                print(f"\n  批量下载: python video_dl.py --all {args.url!r}")
                sys.exit(0)
            results = smartedu.download_many(
                [v["url"] for v in series["videos"]],
                args.output, args.quality, folder=series["folder"])
            print(f"\n  已下载 {len(results)}/{len(series['videos'])} 个:")
            for fp in results:
                print(f"    {fp}")
            sys.exit(0 if results else 1)

        if platform == "bilibili":
            filepath = bilibili.download(args.url, args.output, args.quality)
        elif platform == "douyin":
            filepath = douyin.download(args.url, args.output, args.quality)
        elif platform == "xiaohongshu":
            filepath = xiaohongshu.download(args.url, args.output, args.quality)
        elif platform == "smartedu":
            filepath = smartedu.download(args.url, args.output, args.quality)
        else:
            print(f"  不支持的平台", file=sys.stderr)
            sys.exit(1)

        print(f"\n  {filepath}")

    except KeyboardInterrupt:
        print("\n  用户中断", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        print(f"\n  失败: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

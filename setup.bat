@echo off
chcp 65001 >nul
title 视频下载器 — 环境配置

echo.
echo  ╔══════════════════════════════╗
echo  ║   视频下载器 环境配置       ║
echo  ╚══════════════════════════════╝
echo.

:: 检查 Python
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo  [错误] 未找到 Python，请先安装 Python 3.10+
    echo  下载地址: https://www.python.org/downloads/
    echo  安装时务必勾选 "Add Python to PATH"
    pause
    exit /b 1
)
python --version
echo.

:: 安装依赖
echo  [1/3] 安装 Python 依赖...
pip install -r requirements.txt -q
if %errorlevel% neq 0 (
    echo  [错误] 依赖安装失败，请检查网络连接
    pause
    exit /b 1
)
echo  依赖安装完成 ✓
echo.

:: 安装 aria2（可选，加速 B站下载）
echo  [2/3] 安装 aria2（B站下载加速，可选）...
where aria2c >nul 2>&1
if %errorlevel% equ 0 (
    echo  aria2 已安装 ✓
) else (
    winget install --id aria2.aria2 -e --accept-source-agreements --accept-package-agreements >nul 2>&1
    if %errorlevel% equ 0 (
        echo  aria2 安装完成 ✓
    ) else (
        echo  [提示] aria2 安装失败，B站下载使用内置下载器
        echo  可手动安装: winget install aria2.aria2  或  https://github.com/aria2/aria2/releases
    )
)
echo.

:: 安装浏览器内核
echo  [3/3] 安装浏览器内核（抖音+小红书需要）...
echo  安装 patchright Chromium（抖音引擎）...
python -m patchright install chromium
if %errorlevel% neq 0 (
    echo  [警告] patchright 浏览器安装失败，抖音功能可能不可用
    echo  稍后可手动运行: python -m patchright install chromium
)
echo  安装 playwright Chromium（小红书）...
python -m playwright install chromium
if %errorlevel% neq 0 (
    echo  [警告] playwright 浏览器安装失败，小红书浏览器降级功能不可用
    echo  稍后可手动运行: python -m playwright install chromium
)
echo  浏览器安装步骤完成 ✓

echo.
echo  ═══════════════════════════════
echo   配置完成！双击 gui.py 或运行:
echo   python gui.py
echo  ═══════════════════════════════
pause

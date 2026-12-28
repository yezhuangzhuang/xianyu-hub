@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 闲鱼多账号工作台

if not exist ".venv\Scripts\python.exe" (
  echo [首次运行] 正在创建虚拟环境并安装依赖，请稍候...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install -r requirements.txt
  .venv\Scripts\playwright.exe install chromium
)

echo 启动中，浏览器会自动打开 http://127.0.0.1:8765
.venv\Scripts\python.exe run.py
echo.
echo 服务已停止。按任意键关闭窗口。
pause >nul

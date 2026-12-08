@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist "dist\FupanBox\FupanBox.exe" (
  echo 未找到 APP，请先运行 PyInstaller 打包命令，或确认 dist\FupanBox 目录存在。
  pause
  exit /b 1
)
start "" "dist\FupanBox\FupanBox.exe"
echo 复盘盒子已启动，浏览器将自动打开。

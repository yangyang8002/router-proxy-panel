@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1

set "PYW="
for %%P in (pythonw.exe) do set "PYW=%%~$PATH:P"
if "%PYW%"=="" (
  echo 找不到 pythonw.exe，请先安装 Python 3 并加入 PATH。
  pause
  exit /b 1
)

rem 面板已在运行也没关系：新进程会因端口占用退出，这里再打开一次页面即可
start "" "%PYW%" "%~dp0app.py"
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:10146/"
exit /b 0

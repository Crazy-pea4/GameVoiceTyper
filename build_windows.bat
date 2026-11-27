@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未找到 python，请先安装 64 位 Python 3.10-3.13 并勾选 Add to PATH。
    pause
    exit /b 1
)

echo [1/3] 安装依赖...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
    echo [错误] 依赖安装失败。
    pause
    exit /b 1
)

echo [2/3] 打包 exe...
python -m PyInstaller --noconfirm --clean GameVoiceTyper.spec
if errorlevel 1 (
    echo [错误] 打包失败，请查看上面的日志。
    pause
    exit /b 1
)

echo [3/3] 完成
echo.
echo 已生成：%cd%\dist\GameVoiceTyper.exe
echo 首次运行时会在 exe 同目录自动创建 config.yaml、secrets.yaml 和 logs 文件夹。
echo 如果游戏以管理员权限运行，请右键 exe 选择“以管理员身份运行”。
echo.
pause

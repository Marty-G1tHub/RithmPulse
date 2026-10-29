@echo off
rem 构建 dist\RithmPulse.exe（PyInstaller 单文件）。
rem 版本号只改 VERSION.txt；文件版本资源、LiveProbe 版本、窗口标题都从它来。
rem 用法：build.bat          本地构建，完成后归档到 releases\<版本>\
rem       build.bat noarchive  只构建（CI 使用）
setlocal
cd /d "%~dp0"

where python >nul 2>&1 || (echo python not in PATH & exit /b 1)
python -c "import PyInstaller" 2>nul || (echo PyInstaller missing: python -m pip install -r requirements-build.txt & exit /b 1)
where dotnet >nul 2>&1 || (echo dotnet SDK not in PATH - required to build LiveProbe & exit /b 1)

set /p VER=<VERSION.txt
echo [build] version %VER%

if not exist build mkdir build
python tools\gen_version_info.py build\file_version_info.txt || exit /b 1

echo [build] LiveProbe
dotnet publish probe\LiveProbe\LiveProbe.csproj -c Release -r win-x64 --self-contained false -o hooks || exit /b 1

echo [build] PyInstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name RithmPulse ^
  --icon "%~dp0app.ico" ^
  --manifest "%~dp0app.manifest" ^
  --paths "%~dp0src" ^
  --distpath "%~dp0dist" ^
  --workpath "%~dp0build\pyi" ^
  --specpath "%~dp0build" ^
  --version-file "%~dp0build\file_version_info.txt" ^
  --add-data "%~dp0hooks\LiveProbe.exe;hooks" ^
  --add-data "%~dp0app.ico;." ^
  --add-data "%~dp0VERSION.txt;." ^
  "%~dp0src\watch.py" || exit /b 1

if /i not "%~1"=="noarchive" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0archive-dist.ps1"
  if errorlevel 1 echo WARNING: build ok, archive refused or failed - see message above
)

echo.
echo OK: %~dp0dist\RithmPulse.exe  (v%VER%)
endlocal

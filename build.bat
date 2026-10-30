@echo off
rem 构建 RithmPulse 单文件 exe（PyInstaller）。
rem 版本号只改 VERSION.txt；文件版本资源、LiveProbe 版本、窗口标题都从它来。
rem 用法：build.bat                  普通版 dist\RithmPulse.exe，完成后归档到 releases\<版本>\
rem       build.bat noarchive        只构建（CI 使用）
rem       build.bat dotnet [noarchive]  自带 .NET 运行时的版本 dist\RithmPulse-dotnet.exe
rem 普通版的 LiveProbe 依赖本机 .NET 8 运行时；dotnet 版把运行时打进 LiveProbe.exe（自包含单文件、压缩）。
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%"

rem 不用 goto/shift：本文件是 LF 换行，cmd 对 LF 文件的标签跳转不可靠
set ARCHIVE=1
set VARIANT=standard
for %%A in (%*) do (
  if /i "%%~A"=="noarchive" set ARCHIVE=0
  if /i "%%~A"=="dotnet" set VARIANT=dotnet
)

where python >nul 2>&1 || (echo python not in PATH & exit /b 1)
python -c "import PyInstaller" 2>nul || (echo PyInstaller missing: python -m pip install -r requirements-build.txt & exit /b 1)
where dotnet >nul 2>&1 || (echo dotnet SDK not in PATH - required to build LiveProbe & exit /b 1)

set /p VER=<VERSION.txt
echo [build] version %VER% variant %VARIANT%

if not exist build mkdir build
python tools\gen_version_info.py build\file_version_info.txt || exit /b 1
> build\variant.txt echo %VARIANT%

rem 两种发布参数不同，先清掉中间产物，免得增量构建混用
if exist probe\LiveProbe\obj rd /s /q probe\LiveProbe\obj
if exist probe\LiveProbe\bin rd /s /q probe\LiveProbe\bin

echo [build] LiveProbe (%VARIANT%)
if /i "%VARIANT%"=="dotnet" (
  set "PROBEDIR=hooks-dotnet"
  set "APPNAME=RithmPulse-dotnet"
  if exist hooks-dotnet rd /s /q hooks-dotnet
  dotnet publish probe\LiveProbe\LiveProbe.csproj -c Release -r win-x64 --self-contained true -p:IncludeNativeLibrariesForSelfExtract=true -p:EnableCompressionInSingleFile=true -o hooks-dotnet || exit /b 1
) else (
  set "PROBEDIR=hooks"
  set "APPNAME=RithmPulse"
  dotnet publish probe\LiveProbe\LiveProbe.csproj -c Release -r win-x64 --self-contained false -o hooks || exit /b 1
)
if not exist "%PROBEDIR%\LiveProbe.exe" (echo LiveProbe.exe missing in %PROBEDIR% & exit /b 1)

echo [build] PyInstaller %APPNAME%
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name %APPNAME% ^
  --icon "%ROOT%app.ico" ^
  --manifest "%ROOT%app.manifest" ^
  --paths "%ROOT%src" ^
  --distpath "%ROOT%dist" ^
  --workpath "%ROOT%build\pyi-%VARIANT%" ^
  --specpath "%ROOT%build" ^
  --version-file "%ROOT%build\file_version_info.txt" ^
  --add-data "%ROOT%%PROBEDIR%\LiveProbe.exe;hooks" ^
  --add-data "%ROOT%build\variant.txt;." ^
  --add-data "%ROOT%app.ico;." ^
  --add-data "%ROOT%VERSION.txt;." ^
  "%ROOT%src\watch.py" || exit /b 1

if "%ARCHIVE%"=="1" (
  if /i "%VARIANT%"=="standard" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%archive-dist.ps1"
    if errorlevel 1 echo WARNING: build ok, archive refused or failed - see message above
  ) else (
    echo [build] dotnet variant is not archived
  )
)

echo.
echo OK: %ROOT%dist\%APPNAME%.exe  (v%VER%, %VARIANT%)
endlocal

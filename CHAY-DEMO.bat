@echo off
rem Nhap dup de chay thu OGK. Lan dau tu tao .venv va cai thu vien (can Internet).
rem Tham so them duoc chuyen cho "ogk demo": --reset, --no-browser, --no-tray, --once
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"

if exist ".venv\.ogk-ready" goto run

echo ============================================================
echo  OGK - lan chay dau: tao moi truong va cai thu vien (1-3 phut)
echo ============================================================
if not exist "%PY%" (
    py -3.11 -m venv .venv 2>nul || python -m venv .venv
)
if not exist "%PY%" (
    echo.
    echo [LOI] Khong tim thay Python 3.11 tro len.
    echo       Cai Python 3.11 tu python.org, nho tick "Add python.exe to PATH", roi chay lai.
    pause
    exit /b 1
)
"%PY%" -m pip install --disable-pip-version-check -q --upgrade pip
"%PY%" -m pip install --disable-pip-version-check -e .
if errorlevel 1 (
    echo.
    echo [LOI] Cai thu vien that bai. Kiem tra ket noi mang roi chay lai file nay.
    pause
    exit /b 1
)
echo ok> ".venv\.ogk-ready"

:run
echo.
echo  Dang chay demo. Dashboard: http://127.0.0.1:8770/web/login
echo  Tai khoan: phuhuynh@example.com / matkhau-demo-123
echo  Bam Ctrl+C trong cua so nay de dung.
echo.
set PYTHONIOENCODING=utf-8
"%PY%" -m ogk demo %*
if errorlevel 1 pause

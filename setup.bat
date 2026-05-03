@echo off
setlocal

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m playwright install

echo.
echo Press any key to close...
pause >nul

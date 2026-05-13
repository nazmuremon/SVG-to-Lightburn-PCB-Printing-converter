@echo off
cd /d "%~dp0"
echo Installing required Python packages...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
pause

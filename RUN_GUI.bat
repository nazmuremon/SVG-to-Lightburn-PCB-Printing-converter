@echo off
cd /d "%~dp0"
python pcb_svg_to_lightburn.py --gui
pause

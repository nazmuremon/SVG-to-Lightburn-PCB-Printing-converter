@echo off
cd /d "%~dp0"
REM Change the SVG path below, or use RUN_GUI.bat.
python pcb_svg_to_lightburn.py --input "C:\path\to\your\top layer.svg" --output-dir "%USERPROFILE%\Desktop\LightBurn_Output"
pause

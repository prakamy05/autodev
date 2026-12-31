@echo off
pip install -r requirements.txt
pyinstaller --onefile --noconsole --hidden-import pystray._win32 --name AutoDevLocal app.py
echo Built: dist\AutoDevLocal.exe
pause

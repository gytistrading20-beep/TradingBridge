@echo off
echo Installing requirements...
python -m pip install -r requirements.txt numpy

echo Downloading ngrok...
python download_ngrok.py

echo Building executable...
python -m PyInstaller --onefile --noconsole --name "TradingBridge" --icon=icon.ico --add-binary "ngrok.exe;." --add-data "icon.ico;." --hidden-import=numpy main.py

echo Build complete. Check 'dist' folder.
pause

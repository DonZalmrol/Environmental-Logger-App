@echo off
echo ============================================
echo   Building Environmental Logger
echo ============================================
echo.
echo [1/2] Installing dependencies...
pip install -r requirements.txt pyinstaller
echo.
echo [2/2] Building .exe with PyInstaller...
pyinstaller --onefile --windowed ^
  --name "EnvironmentalLogger" ^
  --icon "icon.ico" ^
  env_logger.py
echo.
echo ============================================
echo   Done!  Output: dist\EnvironmentalLogger.exe
echo ============================================
pause

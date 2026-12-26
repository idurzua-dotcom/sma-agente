@echo off
chcp 65001 >nul
set "DESTINO=%USERPROFILE%\vigia-causas"
if not exist "%~dp0vigia.py" (
  echo Primero extrae el ZIP completo: clic derecho, "Extraer todo".
  pause
  exit /b 1
)
if not exist "%DESTINO%\config.json" (
  echo El vigia no esta instalado en este computador. Usa INSTALAR-WINDOWS.bat
  pause
  exit /b 1
)
copy /Y "%~dp0vigia.py" "%DESTINO%\vigia.py" >nul || goto error
"%DESTINO%\venv\Scripts\python.exe" "%DESTINO%\vigia.py" mensaje || goto error
pause
exit /b 0
:error
echo.
echo El programa se actualizo, pero CallMeBot no acepto el mensaje. Copia este resultado en el chat.
pause
exit /b 1

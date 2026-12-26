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
"%DESTINO%\venv\Scripts\python.exe" "%DESTINO%\vigia.py" agregar || goto error
pause
exit /b 0
:error
echo.
echo No se agrego el numero. El vigia sigue avisando a los numeros anteriores.
pause
exit /b 1

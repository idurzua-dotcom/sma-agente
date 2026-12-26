@echo off
chcp 65001 >nul
set "DESTINO=%USERPROFILE%\vigia-causas"
if not exist "%~dp0vigia.py" (
  echo Primero extrae el ZIP completo: clic derecho, "Extraer todo".
  pause
  exit /b 1
)
where py >nul 2>nul
if errorlevel 1 (
  echo Instalando Python...
  winget install -e --id Python.Python.3.12 --scope user
  echo.
  echo Cuando termine, cierra esta ventana y vuelve a abrir INSTALAR-WINDOWS.bat
  pause
  exit /b 1
)
if not exist "%DESTINO%" mkdir "%DESTINO%"
copy /Y "%~dp0vigia.py" "%DESTINO%\vigia.py" >nul || goto error
py -3 -m venv "%DESTINO%\venv" || goto error
set "PY=%DESTINO%\venv\Scripts\python.exe"
"%PY%" -m pip install --quiet playwright certifi || goto error
echo.
echo === 1 de 3: probando el portal del tribunal ===
"%PY%" "%DESTINO%\vigia.py" probar || goto portal
echo.
echo === 2 de 3: WhatsApp ===
"%PY%" "%DESTINO%\vigia.py" configurar || goto error
echo.
echo === 3 de 3: primera lectura y programacion ===
"%PY%" "%DESTINO%\vigia.py" revisar || goto error
"%PY%" "%DESTINO%\vigia.py" instalar || goto error
pause
exit /b 0
:portal
echo.
echo El portal no se pudo leer bien. No se programo nada.
echo Copia este resultado en el chat de Claude.
pause
exit /b 1
:error
echo.
echo Algo fallo y la instalacion no termino. Copia este resultado en el chat, sin tu clave.
pause
exit /b 1

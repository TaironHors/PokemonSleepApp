@echo off
setlocal
set "SOURCE=%~dp0PokemonSleep"
set "DEST=%USERPROFILE%\Documents\Pokemon Sleep"
set "SHORTCUT=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Pokemon Sleep.lnk"

if not exist "%SOURCE%\PokemonSleep.exe" (
  echo No encuentro PokemonSleep.exe. Extrae todo el archivo ZIP antes de instalar.
  pause
  exit /b 1
)

if not exist "%DEST%" mkdir "%DEST%"
if errorlevel 1 (
  echo No se pudo crear la carpeta de la aplicacion.
  pause
  exit /b 1
)

robocopy "%SOURCE%" "%DEST%" /E /COPY:DAT /DCOPY:DAT /R:2 /W:1 >nul
if errorlevel 8 (
  echo No se pudieron copiar los archivos de la aplicacion.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$menuPath = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'; $appPath = Join-Path $env:USERPROFILE 'Documents\Pokemon Sleep'; New-Item -ItemType Directory -Force -Path $menuPath | Out-Null; $shell = New-Object -ComObject WScript.Shell; $shortcut = $shell.CreateShortcut((Join-Path $menuPath 'Pokemon Sleep.lnk')); $shortcut.TargetPath = Join-Path $appPath 'PokemonSleep.exe'; $shortcut.WorkingDirectory = $appPath; $shortcut.Save(); $uninstaller = $shell.CreateShortcut((Join-Path $menuPath 'Desinstalar Pokemon Sleep.lnk')); $uninstaller.TargetPath = Join-Path $appPath 'uninstall.bat'; $uninstaller.WorkingDirectory = $appPath; $uninstaller.Save()"
if errorlevel 1 (
  echo La aplicacion se copio, pero no se pudo crear el acceso directo.
  pause
  exit /b 1
)

echo.
echo Instalacion completada. Puedes abrir Pokemon Sleep desde el menu Inicio.
start "" "%DEST%\PokemonSleep.exe"
if errorlevel 1 (
  echo Windows impidio iniciar la aplicacion. La instalacion y el acceso directo si quedaron creados.
  echo Si este equipo esta administrado, consulta con su administrador.
  pause
  exit /b 0
)

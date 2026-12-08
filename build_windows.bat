@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  py -m venv .venv
  if errorlevel 1 (
    echo No se pudo preparar Python para compilar la aplicacion.
    if not defined CI pause
    exit /b 1
  )
)

".venv\Scripts\python.exe" -m pip install -r requirements-build.txt
if errorlevel 1 (
  echo No se pudieron instalar las herramientas de compilacion.
  if not defined CI pause
  exit /b 1
)

".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onedir --name PokemonSleep --add-data "templates;templates" --add-data "static;static" --add-data "recipe_catalog.json;." desktop.py
if errorlevel 1 (
  echo No se pudo crear el programa de Windows.
  if not defined CI pause
  exit /b 1
)

copy /Y "uninstall.bat" "dist\PokemonSleep\uninstall.bat" >nul
if errorlevel 1 (
  echo No se pudo preparar el desinstalador.
  if not defined CI pause
  exit /b 1
)

copy /Y "install.bat" "dist\install.bat" >nul
if errorlevel 1 (
  echo No se pudo preparar el instalador.
  if not defined CI pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path '.\dist\PokemonSleep','.\dist\install.bat' -DestinationPath '.\dist\PokemonSleep-Windows.zip' -Force"
if errorlevel 1 (
  echo No se pudo crear el archivo ZIP.
  if not defined CI pause
  exit /b 1
)

where ISCC.exe >nul 2>nul
if errorlevel 1 (
  echo Inno Setup no esta instalado; se genero el paquete ZIP, pero no el Setup.exe.
) else (
  if defined APP_VERSION (
    ISCC.exe "/DMyAppVersion=%APP_VERSION%" PokemonSleep.iss
  ) else (
    ISCC.exe PokemonSleep.iss
  )
  if errorlevel 1 (
    echo No se pudo crear PokemonSleep-Setup.exe.
    if not defined CI pause
    exit /b 1
  )
)

echo.
echo Listo: dist\PokemonSleep-Windows.zip
if exist "dist\PokemonSleep-Setup.exe" echo Listo: dist\PokemonSleep-Setup.exe
if not defined CI pause

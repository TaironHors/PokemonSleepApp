@echo off
setlocal

choice /C SN /N /M "Desinstalar Pokémon Sleep? Se conservará el inventario [S/N]: "
if errorlevel 2 exit /b 0

powershell -NoProfile -ExecutionPolicy Bypass -Command "if (Get-Process -Name PokemonSleep -ErrorAction SilentlyContinue) { exit 1 }"
if errorlevel 1 (
  echo Cierra Pokemon Sleep antes de desinstalarlo.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "$menuPath = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'; Remove-Item -LiteralPath (Join-Path $menuPath 'Pokemon Sleep.lnk') -Force -ErrorAction SilentlyContinue; Remove-Item -LiteralPath (Join-Path $menuPath 'Desinstalar Pokemon Sleep.lnk') -Force -ErrorAction SilentlyContinue; $cleanup = 'Start-Sleep -Seconds 2; $path = Join-Path $env:USERPROFILE ''Documents\Pokemon Sleep''; Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue'; Start-Process -FilePath powershell.exe -WindowStyle Hidden -WorkingDirectory $env:TEMP -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $cleanup)"
if errorlevel 1 (
  echo No se pudo iniciar la desinstalacion.
  pause
  exit /b 1
)

echo Se inicio la desinstalacion. El inventario y los datos de usuario se conservaran.
exit /b 0

@echo off
chcp 65001 >nul
powershell -NoProfile -Command "Remove-Item -LiteralPath ([Environment]::GetFolderPath('Startup')+'\Bambu Monitor.lnk') -ErrorAction SilentlyContinue"
echo Автозапуск выключен (уже запущенное приложение работает до перезагрузки).
pause

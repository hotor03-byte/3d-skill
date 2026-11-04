@echo off
rem Bambu Monitor запускается при входе в Windows, без окна; журнал: data\monitor.log
cd /d "%~dp0"
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Bambu Monitor.lnk'); $s.TargetPath='%~dp0.venv\Scripts\pythonw.exe'; $s.Arguments='run.py --no-browser --log-file data\monitor.log'; $s.WorkingDirectory='%~dp0'; $s.Save()"
echo Готово: Bambu Monitor будет запускаться при входе в Windows.
echo Открыть: http://127.0.0.1:8765  (или Запуск.bat)
pause

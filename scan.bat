@echo off
rem Earnings Evaluator: run a scan, then commit and push data\ only.
rem Schedule with Windows Task Scheduler on weekdays at 10:30 AM and 3:00 PM ET (see README).
setlocal
cd /d "%~dp0"

echo ==== %date% %time% ==== >> scan.log
".venv\Scripts\python.exe" -W ignore -m scanner.run >> scan.log 2>&1
if errorlevel 1 (
  echo Scan failed, nothing committed. See scan.log >> scan.log
  exit /b 1
)

git add data
git diff --cached --quiet -- data && (
  echo No data changes to commit. >> scan.log
  exit /b 0
)
git commit -m "Scan %date% %time%" -- data >> scan.log 2>&1
git push >> scan.log 2>&1
if errorlevel 1 echo Push failed: check that git can reach GitHub. >> scan.log
endlocal

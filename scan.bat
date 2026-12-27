@echo off
rem Earnings Evaluator: run a full scan, then commit and push data\ only.
rem Schedule with Windows Task Scheduler on weekdays (see README).
setlocal
cd /d "%~dp0"

echo ==== %date% %time% ==== >> scan.log
".venv\Scripts\python.exe" -W ignore -m scanner.run >> scan.log 2>&1
if errorlevel 1 (
  echo Scan failed, nothing committed. See scan.log >> scan.log
  exit /b 1
)

rem retrain the direction model once a week (skips quickly when the saved model is newer)
".venv\Scripts\python.exe" -W ignore -m scanner.train_direction --if-older-than 7 >> scan.log 2>&1

rem refresh the sector P/E peer table once a week
".venv\Scripts\python.exe" -W ignore -m scanner.peers --if-older-than 7 >> scan.log 2>&1

git add data
git diff --cached --quiet -- data && (
  echo No data changes to commit. >> scan.log
  exit /b 0
)
git commit -m "Scan %date% %time%" -- data >> scan.log 2>&1
git push >> scan.log 2>&1
if errorlevel 1 echo Push failed: check that git can reach GitHub. >> scan.log
endlocal

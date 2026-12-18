@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv312\Scripts\python.exe" (
  py -3.12 -m venv .venv312 || exit /b 1
)
set "PY=.venv312\Scripts\python.exe"
"%PY%" -c "import sys;sys.exit(sys.version_info[:2] != (3,12) or sys.maxsize < 2**32)" || exit /b 1
"%PY%" -m pip install -r requirements-build.txt -r requirements.txt || exit /b 1
"%PY%" -X utf8 scripts\build.py %*
exit /b %errorlevel%

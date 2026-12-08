@echo off
setlocal
title ImageStitchToolkit
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" goto requirements
where uv >nul 2>&1
if errorlevel 1 (
  py -3.12 -m venv .venv
) else (
  uv venv --python 3.12 .venv
)
if errorlevel 1 goto failed
:requirements
fc /b requirements.txt ".venv\stitch-requirements.txt" >nul 2>&1
if not errorlevel 1 goto start
where uv >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m ensurepip --upgrade
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
) else (
  uv pip install --python ".venv\Scripts\python.exe" -r requirements.txt
)
if errorlevel 1 goto failed
copy /y requirements.txt ".venv\stitch-requirements.txt" >nul
:start
".venv\Scripts\python.exe" stitch.py serve --open %*
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo Check the messages above. First launch requires uv or 64-bit Python 3.12 and access to the dependencies.
pause
popd
exit /b 1

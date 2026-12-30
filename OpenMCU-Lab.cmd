@echo off
setlocal
pushd "%~dp0" || exit /b 1
if "%~1"=="" (
    python -u lab.py studio --open
) else (
    python -u lab.py studio --open --project "%~f1"
)
set "lab_result=%errorlevel%"
if not "%lab_result%"=="0" pause
popd
exit /b %lab_result%

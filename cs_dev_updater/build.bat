@echo off
rem CSDEV_SRC is the checkout, CSDEV_PRESET the CMake preset to build and
rem CSDEV_VCVARS the full path of vcvars64.bat.
call "%CSDEV_VCVARS%"
if errorlevel 1 exit /b 1
cd /d "%CSDEV_SRC%"
if errorlevel 1 exit /b 1
if "%CSDEV_PRESET%"=="Dev-Fast" goto :dev

rem No preset arguments: commits before June 2026 do not accept the faster "Dev ALL".
call .\BuildRelease.bat
exit /b %ERRORLEVEL%

:dev
rem This preset only builds the DLL and has no AIO target. Installing makes the same folder.
call .\BuildRelease.bat Dev-Fast
if errorlevel 1 exit /b 1
cmake --install build\Dev-Fast --prefix "%CSDEV_SRC%\build\Dev-Fast\aio"
exit /b %ERRORLEVEL%

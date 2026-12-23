@echo off
pushd "%~dp0"
"%~dp0runtime\python.exe" -I -B "%~dp0test_workshop.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_patch_preview.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_preview_integration.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_project_manifest.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_job_preflight.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_scoped_session.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_desktop_awareness.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_calculator_semantic.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_native_controls.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_worker.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_semantic_control.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_freefall.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_power_tools.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_focus_guard.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_voice_control.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0engine\test_voice_dispatcher.py"
if errorlevel 1 goto failed
"%~dp0runtime\python.exe" -I -B "%~dp0verify_mcp.py"
if errorlevel 1 goto failed
echo HS-038 FREEFALL OFFLINE VERIFICATION PASS
popd
pause
exit /b 0
:failed
echo HS-038 FREEFALL OFFLINE VERIFICATION FAILED. Do not connect.
popd
pause
exit /b 1

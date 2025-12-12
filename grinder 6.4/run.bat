@echo off
echo ========================================
echo    Hybrid Price Chart
echo ========================================
echo.

echo Проверка папки logs...
if not exist "logs" mkdir logs

echo Запуск приложения...
python main_refactored.py

echo.
echo Приложение завершено.
pause

@echo off
chcp 65001 >nul
echo ================================================
echo Установка зависимостей для Grinder 
echo ================================================
echo.

REM Проверка наличия Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ОШИБКА] Python не найден!
    echo Пожалуйста, установите Python 3.7 или новее с https://www.python.org/
    echo.
    pause
    exit /b 1
)

echo [OK] Python найден:
python --version
echo.

REM Обновление pip
echo Обновление pip...
python -m pip install --upgrade pip
if errorlevel 1 (
    echo [ПРЕДУПРЕЖДЕНИЕ] Не удалось обновить pip
    echo Продолжаем установку зависимостей...
    echo.
)

REM Установка зависимостей
echo.
echo Установка зависимостей из requirements.txt...
echo ------------------------------------------------
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [ОШИБКА] Не удалось установить зависимости!
    echo Проверьте подключение к интернету и попробуйте снова.
    echo.
    pause
    exit /b 1
)

echo.
echo ================================================
echo [УСПЕХ] Все зависимости успешно установлены!
echo ================================================
echo.
echo Для запуска программы используйте run.bat
echo.
pause



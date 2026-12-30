@echo off
chcp 65001 >nul
title TTS Fala - Encerrar
cd /d "%~dp0"

echo ============================================
echo           TTS Fala - encerrando
echo ============================================
echo.

set "found="
for /f "tokens=5" %%p in ('netstat -ano ^| findstr /r ":5000 .*LISTENING"') do (
    taskkill /f /pid %%p >nul 2>&1
    set "found=1"
)

if defined found (
    echo App encerrado com sucesso.
) else (
    echo Nenhum app rodando na porta 5000.
)

echo.
pause

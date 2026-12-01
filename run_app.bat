@echo off
chcp 65001 > nul
title StarCrypto Academy & News Radar
cd /d "%~dp0"
echo Запуск StarCrypto Academy & News Radar...
python main.py
pause

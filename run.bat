@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".env" (
    echo [ERROR] ไม่พบไฟล์ .env
    echo กรุณาคัดลอก .env.example เป็น .env แล้วใส่ DISCORD_TOKEN และ GEMINI_API_KEY ก่อนรันครับ
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [INFO] กำลังสร้าง Virtual Environment...
    py -m venv .venv
    .venv\Scripts\pip.exe install -r requirements.txt
)

set PYTHONPATH=src
echo [INFO] กำลังเปิดใช้งาน D&D AI Dungeon Master Bot...
.venv\Scripts\python.exe -m dnd_dm_bot
pause

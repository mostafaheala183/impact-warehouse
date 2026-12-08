@echo off
chcp 65001 >nul
title IMPACT WMS - رابط الوصول السحابي الفوري

echo.
echo  ╔══════════════════════════════════════════════════════╗
echo  ║     IMPACT WMS - تشغيل الرابط الخارجي (Cloudflare)   ║
echo  ║               جاري تشغيل الرابط السريع...            ║
echo  ╚══════════════════════════════════════════════════════╝
echo.

cd /d "%~dp0"

:: التحقق من وجود cloudflared
if not exist "cloudflared.exe" (
    echo [!] جاري تجهيز أداة الاتصال السحابي لأول مرة...
    curl.exe -L -o "cloudflared.exe" https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe
)

echo.
echo [*] جاري تشغيل الرابط الخارجي الآمن...
echo [*] سيظهر لك رابط ينتهي بـ trycloudflare.com
echo [*] افتح هذا الرابط من أي موبايل أو كمبيوتر في أي مكان في العالم!
echo.

cloudflared.exe tunnel --url http://127.0.0.1:5050
pause

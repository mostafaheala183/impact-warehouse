@echo off
chcp 65001 >nul
title IMPACT WMS - تحذير أمني قبل النشر الخارجي

echo.
echo  ==============================================================
echo   تحذير أمني: تشغيل نفق Cloudflare ينشر النظام على الإنترنت العام!
echo   تأكد من تغيير جميع كلمات المرور الافتراضية وتعيين SECRET_KEY
echo  ==============================================================
echo.
set /p CONFIRM="اكتب YES بالضبط للتأكيد الصريح على النشر العام (أو اضغط Enter للإلغاء): "
if /i not "%CONFIRM%"=="YES" (
    echo [!] تم إلغاء النشر الخارجي بأمان.
    pause
    exit /b 1
)

cd /d "%~dp0"

if not exist "cloudflared.exe" (
    echo [!] أداة cloudflared.exe غير موجودة في المجلد.
    pause
    exit /b 1
)

echo [*] جاري تشغيل النفق الخارجي...
cloudflared.exe tunnel --url http://127.0.0.1:5050
pause

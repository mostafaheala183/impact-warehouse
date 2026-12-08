@echo off
chcp 65001 >nul
title IMPACT - نظام إدارة المستودعات

echo.
echo  ╔══════════════════════════════════════════════════════╗
echo  ║          IMPACT - نظام إدارة المستودعات             ║
echo  ║               جاري التشغيل...                        ║
echo  ╚══════════════════════════════════════════════════════╝
echo.

:: الانتقال لمجلد السيستم
cd /d "%~dp0"

:: التحقق من وجود Python
python --version >nul 2>&1
if errorlevel 1 (
    echo  [خطأ] Python غير موجود على الجهاز!
    echo.
    echo  يرجى تحميل Python من:
    echo  https://www.python.org/downloads/
    echo  (اختر النسخة 3.10 أو أحدث)
    echo  ⚠️  تأكد من تفعيل خيار "Add Python to PATH" أثناء التثبيت
    echo.
    pause
    exit /b 1
)

:: تثبيت المكتبات إذا لم تكن موجودة
echo  [1/3] جاري التحقق من المكتبات...
python -c "import flask" >nul 2>&1
if errorlevel 1 (
    echo  [2/3] جاري تثبيت المكتبات (مرة واحدة فقط)...
    pip install -r requirements.txt --quiet
    if errorlevel 1 (
        echo  [خطأ] فشل تثبيت المكتبات. تحقق من اتصال الإنترنت.
        pause
        exit /b 1
    )
) else (
    echo  [2/3] المكتبات موجودة ✓
)

echo  [3/3] جاري تشغيل السيستم...
echo.

:: الحصول على عنوان IP المحلي
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do (
    set LOCAL_IP=%%a
    goto :found
)
:found
set LOCAL_IP=%LOCAL_IP: =%

echo  ╔══════════════════════════════════════════════════════╗
echo  ║   ✅ السيستم شغال - افتح المتصفح على:              ║
echo  ║                                                      ║
echo  ║   جهازك الحالي:  http://127.0.0.1:5050             ║
echo  ║   من أي جهاز:    http://%LOCAL_IP%:5050            ║
echo  ║                                                      ║
echo  ║   اضغط Ctrl+C لإيقاف السيستم                       ║
echo  ╚══════════════════════════════════════════════════════╝
echo.

:: فتح المتصفح تلقائياً بعد ثانيتين
start "" timeout /t 2 >nul
start "" "http://127.0.0.1:5050"

:: تشغيل السيستم (على الشبكة + الجهاز المحلي)
python -c "
import app, socket
# تشغيل على كل الشبكة حتى يُفتح من أي جهاز
app.app.run(host='0.0.0.0', port=5050, debug=False)
"

echo.
echo  [i] تم إيقاف السيستم.
pause

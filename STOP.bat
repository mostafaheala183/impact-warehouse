@echo off
chcp 65001 >nul
title إيقاف IMPACT WMS

echo جاري إيقاف السيستم...
taskkill /f /im python.exe >nul 2>&1
echo ✅ تم الإيقاف.
timeout /t 2 >nul

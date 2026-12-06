#!/bin/bash
# Emergency Watchdog: ตรวจสอบเน็ตสำรองทุก 15 นาทีผ่าน cron
# ถ้ายิงออกเน็ตไม่ได้ และ service kku-autologin หยุดทำงาน จะสั่ง restart ให้อัตโนมัติ

if ! ping -c 1 -W 5 1.1.1.1 > /dev/null 2>&1 && ! ping -c 1 -W 5 8.8.8.8 > /dev/null 2>&1; then
    if ! systemctl is-active --quiet kku-autologin; then
        echo "$(date): kku-autologin is not active. Restarting service..." >> /var/log/kku-watchdog.log
        systemctl restart kku-autologin
    fi
fi

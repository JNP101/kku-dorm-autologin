#!/bin/bash
# Emergency Watchdog: Fallback connectivity check scheduled every 15 minutes via cron.
# If the internet is unreachable and kku-autologin is not running, restart it automatically.

if ! ping -c 1 -W 5 1.1.1.1 > /dev/null 2>&1 && ! ping -c 1 -W 5 8.8.8.8 > /dev/null 2>&1; then
    if ! systemctl is-active --quiet kku-autologin; then
        echo "$(date): kku-autologin is not active. Restarting service..." >> /var/log/kku-watchdog.log
        systemctl restart kku-autologin
    fi
fi

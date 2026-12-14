#!/usr/bin/env bash
# Codespaces'da: unzip -o ismoil_donate_bot_fixed.zip ismoil_donate_bot_v2.zip ismoil_donate_bot_v2_1.zip ismoil_donate_bot_v2_2.zip && bash deploy.sh
set -e
cd "$(dirname "$0")"
rm -rf ismoil_donate_bot ismoil_donate_bot_stage1-2.zip ismoil_donate_bot_fixed.zip ismoil_donate_bot_v2.zip ismoil_donate_bot_v2_1.zip ismoil_donate_bot_v2_2.zip
git config user.name  >/dev/null 2>&1 || git config --global user.name  "Ismoil"
git config user.email >/dev/null 2>&1 || git config --global user.email "ismoil@users.noreply.github.com"
python3 -m py_compile *.py && echo "✅ Kod sintaksisi to'g'ri"
git add -A
git commit -m "ISMOIL DONATE BOT" || echo "ℹ️ Yangi o'zgarish yo'q"
git push -u origin main
echo ""
echo "✅ GitHub'ga yuklandi. Endi Railway'da shu repo'ni tanlang."

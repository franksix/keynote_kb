#!/bin/zsh
cd "$(dirname "$0")"

echo "正在恢复 Keynote 自定义快捷键..."
python3 hotkeys-manager.py --import my_hotkeys.json

echo "正在恢复 Keynote 原生偏好..."
defaults import com.apple.Keynote com.apple.Keynote.plist 2>/dev/null

echo "正在恢复系统级快捷键..."
defaults import com.apple.symbolichotkeys symbolichotkeys.plist 2>/dev/null

killall cfprefsd 2>/dev/null
echo "完成。请重新打开 Keynote。"

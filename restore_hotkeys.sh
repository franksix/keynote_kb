#!/bin/zsh
cd "$(dirname "$0")"

echo "正在恢复 Keynote 设置备份..."
defaults import com.apple.Keynote com.apple.Keynote.plist 2>/dev/null

echo "正在恢复所有软件的 App 快捷键..."
python3 hotkeys-manager.py --import my_hotkeys.json

if [ -f symbolichotkeys.plist ]; then
  echo "正在恢复系统级快捷键..."
  defaults import com.apple.symbolichotkeys symbolichotkeys.plist 2>/dev/null
fi

killall cfprefsd 2>/dev/null
echo "恢复完成。请退出并重新打开 Keynote 和其他改过快捷键的软件。"
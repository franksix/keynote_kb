#!/bin/zsh
cd "$(dirname "$0")"

echo "1/3 正在恢复 Keynote 设置备份..."
if [ -f com.apple.Keynote.plist ]; then
  defaults import com.apple.Keynote com.apple.Keynote.plist 2>/dev/null
fi

echo "2/3 正在恢复所有应用的 App 快捷键..."
python3 hotkeys-manager.py --import my_hotkeys.json --force

echo "3/3 正在恢复系统级快捷键..."
if [ -f symbolichotkeys.plist ]; then
  defaults import com.apple.symbolichotkeys symbolichotkeys.plist 2>/dev/null
fi

killall cfprefsd 2>/dev/null
echo "恢复完成。请退出并重新打开 Keynote 和其他改过快捷键的软件。"

#!/bin/zsh
cd "$(dirname "$0")"

echo "1/3 正在导出本机快捷键..."
python3 hotkeys-manager.py --export my_hotkeys.json
defaults export com.apple.Keynote com.apple.Keynote.plist
defaults export com.apple.symbolichotkeys symbolichotkeys.plist 2>/dev/null || rm -f symbolichotkeys.plist

echo "2/3 正在更新页面和说明文档..."
python3 update_docs.py

echo "3/3 正在上传到 GitHub..."
git add .
if git diff --cached --quiet; then
  echo "没有新的变化需要提交"
else
  git commit -m "更新快捷键备份"
  git push
fi
echo "完成。"

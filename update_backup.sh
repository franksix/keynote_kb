#!/bin/zsh
cd "$(dirname "$0")"

echo "1/3 正在导出本机快捷键..."
python3 hotkeys-manager.py --export my_hotkeys.json
defaults export com.apple.Keynote com.apple.Keynote.plist
defaults export com.apple.symbolichotkeys symbolichotkeys.plist 2>/dev/null || rm -f symbolichotkeys.plist

echo "2/3 正在更新 README.md 里的快捷键清单..."
python3 - <<'PY'
import json, re
from pathlib import Path

data = json.loads(Path("my_hotkeys.json").read_text(encoding="utf-8"))

def pretty(val):
    mp = {"@": "⌘", "$": "⇧", "~": "⌥", "^": "⌃"}
    order = {"⌃": 0, "⌥": 1, "⇧": 2, "⌘": 3}
    mods, rest = [], []
    for ch in val:
        if ch in mp:
            mods.append(mp[ch])
        else:
            rest.append(ch)
    mods.sort(key=lambda x: order.get(x, 9))
    return "".join(mods) + "".join(rest).upper()

lines = []
if not data:
    lines.append("（暂无自定义快捷键）")
else:
    for app, keys in data.items():
        lines.append(f"### {app}")
        lines.append("")
        for name, combo in keys.items():
            lines.append(f"- {name}：{combo}（{pretty(combo)}）")
        lines.append("")

content = "\n".join(lines).strip()
p = Path("README.md")
text = p.read_text(encoding="utf-8")
text = re.sub(
    r"<!-- HOTKEYS_START -->.*?<!-- HOTKEYS_END -->",
    "<!-- HOTKEYS_START -->\n" + content + "\n<!-- HOTKEYS_END -->",
    text,
    flags=re.S,
)
p.write_text(text, encoding="utf-8")
PY

echo "3/3 正在上传到 GitHub..."
git add .
if git diff --cached --quiet; then
  echo "没有新的变化需要提交"
else
  git commit -m "更新快捷键备份"
  git push
fi
echo "完成。"
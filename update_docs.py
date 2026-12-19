import json, re, html
from pathlib import Path
from datetime import datetime

data = json.loads(Path("my_hotkeys.json").read_text(encoding="utf-8"))

app_names = {
    "com.apple.Keynote": "Keynote 讲演.app",
    "NSGlobalDomain": "所有应用程序",
}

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
    key = "".join(rest)
    if len(key) == 1 and key.isalpha():
        key = key.upper()
    return "".join(mods) + key

html_parts, md_parts = [], []
if not data:
    html_parts.append('<p class="empty">（暂无自定义快捷键）</p>')
    md_parts.append("（暂无自定义快捷键）")
else:
    for app_id, keys in sorted(data.items()):
        title = app_names.get(app_id, app_id)
        html_parts.append('<div class="shortcut-group">')
        html_parts.append(f'  <div class="shortcut-app">{html.escape(title)} <span class="bundle-id">{html.escape(app_id)}</span></div>')
        html_parts.append('  <ul class="shortcut-list">')
        md_title = f"{title}（{app_id}）" if title != app_id else app_id
        md_parts.append(f"### {md_title}")
        md_parts.append("")
        for name, combo in keys.items():
            p = pretty(combo)
            html_parts.append(
                f'    <li><span class="shortcut-name">{html.escape(name)}</span>'
                f'<span class="shortcut-key"><kbd>{html.escape(p)}</kbd>'
                f' <span class="raw">{html.escape(combo)}</span></span></li>'
            )
            md_parts.append(f"- {name}：`{p}`（`{combo}`）")
        html_parts.append('  </ul>')
        html_parts.append('</div>')
        md_parts.append("")

html_content = "\n".join(html_parts).strip()
md_content = "\n".join(md_parts).strip()
now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

for fname, content in [("index.html", html_content), ("README.md", md_content)]:
    p = Path(fname)
    if not p.exists():
        continue
    text = p.read_text(encoding="utf-8")
    text = re.sub(
        r"<!-- HOTKEYS_START -->.*?<!-- HOTKEYS_END -->",
        lambda m: f"<!-- HOTKEYS_START -->\n{content}\n<!-- HOTKEYS_END -->",
        text, flags=re.S,
    )
    text = re.sub(
        r"<!-- UPDATE_TIME_START -->.*?<!-- UPDATE_TIME_END -->",
        lambda m: f"<!-- UPDATE_TIME_START -->{now_str}<!-- UPDATE_TIME_END -->",
        text, flags=re.S,
    )
    p.write_text(text, encoding="utf-8")

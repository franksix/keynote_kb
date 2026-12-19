# keynote_kb 快捷键备份

这个仓库用来保存我在 macOS 里设置的自定义快捷键。

## 当前仓库里的快捷键

<!-- HOTKEYS_START -->
### com.apple.Keynote

- 拷贝动画：@$c（⇧⌘C）
<!-- HOTKEYS_END -->

## 导入：重装系统后恢复快捷键

1. 打开终端，复制下面整段并回车：

```bash
cd ~/Desktop
if [ -d keynote_kb ]; then
  cd keynote_kb
  git pull
else
  git clone https://github.com/franksix/keynote_kb.git
  cd keynote_kb
fi
chmod +x restore_hotkeys.sh
./restore_hotkeys.sh
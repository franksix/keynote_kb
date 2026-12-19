# 快捷键备份

## 当前已备份的快捷键

<!-- HOTKEYS_START -->
### Keynote 讲演.app（com.apple.Keynote）

- 拷贝动画：`⇧⌘C`（`@$c`）
- 粘贴动画：`⇧⌘V`（`@$v`）
<!-- HOTKEYS_END -->

最后更新：<!-- UPDATE_TIME_START -->2026-12-20 01:33:57<!-- UPDATE_TIME_END -->

## 一、备份：把本机快捷键导出并上传到 GitHub

1. 先在“系统设置 → 键盘 → 键盘快捷键 → App 快捷键”里改好快捷键，点击右下角“完成”。
2. 打开“终端”。
3. 输入下面命令并回车：

    cd ~/Desktop/keynote_kb
    ./update_backup.sh

4. 脚本会自动导出本机快捷键、更新本页面和 `index.html` 中的快捷键清单，并推送到 GitHub。

## 二、恢复：重装系统后把快捷键加回电脑

1. 打开“终端”。
2. 输入下面命令并回车：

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

3. 退出并重新打开 Keynote 和其他改过快捷键的软件。
4. 如果改过系统级快捷键，可能需要注销重新登录或重启电脑才生效。

## 注意事项

- 恢复前先退出 Keynote 和其他要恢复快捷键的软件。
- 修改快捷键后必须点击右下角“完成”，再运行备份命令。
- 仓库地址：https://github.com/franksix/keynote_kb

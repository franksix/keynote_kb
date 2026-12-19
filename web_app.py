#!/usr/bin/env python3
import json, os, re, sys, time, html, secrets, threading, subprocess, webbrowser
import urllib.request, urllib.error
from pathlib import Path
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE_DIR = Path(__file__).resolve().parent
PORT = 8765
TOKEN_FILE = Path('/tmp/keynote_kb_panel_token.txt')
REPO_URL = 'https://github.com/franksix/keynote_kb'

APP_NAMES = {
    'com.apple.Keynote': 'Keynote 讲演.app',
    'NSGlobalDomain': '所有应用程序',
}

TOKEN = secrets.token_urlsafe(16)
state_lock = threading.Lock()
op_lock = threading.Lock()
last_ping = time.time()
closing_at = None


def run_cmd(cmd, timeout=120):
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    try:
        p = subprocess.run(
            cmd,
            cwd=str(BASE_DIR),
            text=True,
            capture_output=True,
            timeout=timeout,
            env=env,
        )
        out = ((p.stdout or '') + (p.stderr or '')).strip()
        return p.returncode, out
    except subprocess.TimeoutExpired:
        return 124, '命令执行超时'
    except Exception as e:
        return 1, str(e)


def pretty_combo(val):
    mp = {'@': '⌘', '$': '⇧', '~': '⌥', '^': '⌃'}
    order = {'⌃': 0, '⌥': 1, '⇧': 2, '⌘': 3}
    mods, rest = [], []
    for ch in val:
        if ch in mp:
            mods.append(mp[ch])
        else:
            rest.append(ch)
    mods.sort(key=lambda x: order.get(x, 9))
    key = ''.join(rest)
    if len(key) == 1 and key.isalpha():
        key = key.upper()
    return ''.join(mods) + key


def read_hotkeys_json():
    p = BASE_DIR / 'my_hotkeys.json'
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        return {}


def build_hotkeys_list(data):
    result = []
    for app_id, keys in sorted(data.items()):
        app_name = APP_NAMES.get(app_id, app_id)
        items = []
        for name, combo in keys.items():
            items.append({
                'name': name,
                'combo': combo,
                'pretty': pretty_combo(combo),
            })
        result.append({
            'app_id': app_id,
            'app_name': app_name,
            'keys': items,
        })
    return result


def build_md_hotkeys(data):
    lines = []
    if not data:
        return '（暂无自定义快捷键）'
    for app_id, keys in sorted(data.items()):
        app_name = APP_NAMES.get(app_id, app_id)
        title = f'{app_name}（{app_id}）' if app_name != app_id else app_id
        lines.append(f'### {title}')
        lines.append('')
        for name, combo in keys.items():
            p = pretty_combo(combo)
            lines.append(f'- {name}：`{p}`（`{combo}`）')
        lines.append('')
    return '\n'.join(lines).strip()


def sync_readme():
    data = read_hotkeys_json()
    md = build_md_hotkeys(data)
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    p = BASE_DIR / 'README.md'
    if not p.exists():
        return
    text = p.read_text(encoding='utf-8')
    text = re.sub(
        r'<!-- HOTKEYS_START -->.*?<!-- HOTKEYS_END -->',
        lambda m: f'<!-- HOTKEYS_START -->\n{md}\n<!-- HOTKEYS_END -->',
        text, flags=re.S
    )
    text = re.sub(
        r'<!-- UPDATE_TIME_START -->.*?<!-- UPDATE_TIME_END -->',
        lambda m: f'<!-- UPDATE_TIME_START -->{now_str}<!-- UPDATE_TIME_END -->',
        text, flags=re.S
    )
    p.write_text(text, encoding='utf-8')


def get_status():
    data = read_hotkeys_json()
    p = BASE_DIR / 'my_hotkeys.json'
    last_updated = '未知'
    if p.exists():
        last_updated = datetime.fromtimestamp(p.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')
    return {
        'ok': True,
        'repo_dir': str(BASE_DIR),
        'repo_url': REPO_URL,
        'last_updated': last_updated,
        'hotkeys': build_hotkeys_list(data),
        'has_symbolic': (BASE_DIR / 'symbolichotkeys.plist').exists(),
    }


def do_backup():
    log = []
    def add(msg, cls=''):
        log.append({'text': msg, 'cls': cls})

    add('1/4 导出 App 自定义快捷键...')
    rc, out = run_cmd([sys.executable, 'hotkeys-manager.py', '--export', 'my_hotkeys.json'])
    if rc != 0:
        add('导出 App 快捷键失败：' + out, 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}
    add('已导出 my_hotkeys.json')

    add('导出 Keynote 设置备份...')
    rc, out = run_cmd(['defaults', 'export', 'com.apple.Keynote', 'com.apple.Keynote.plist'])
    if rc != 0:
        add('导出 Keynote 备份提示：' + out, 'log-err')

    add('导出系统级快捷键...')
    rc, out = run_cmd(['defaults', 'export', 'com.apple.symbolichotkeys', 'symbolichotkeys.plist'])
    if rc != 0:
        f = BASE_DIR / 'symbolichotkeys.plist'
        if f.exists():
            f.unlink()
        add('未发现可导出的系统级快捷键，已跳过')
    else:
        add('已导出 symbolichotkeys.plist')

    add('2/4 更新 README 中的快捷键清单...')
    sync_readme()
    add('README 已更新')

    add('3/4 检查并提交 Git 更改...')
    rc, out = run_cmd(['git', 'add', '.'])
    if rc != 0:
        add('git add 失败：' + out, 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}

    rc_diff, _ = run_cmd(['git', 'diff', '--cached', '--quiet'])
    if rc_diff == 0:
        add('没有新的文件变化，无需提交')
    else:
        rc, out = run_cmd(['git', 'commit', '-m', '更新快捷键备份'])
        if rc != 0:
            add('git commit 失败：' + out, 'log-err')
            return {'ok': False, 'log': log, 'status': get_status()}
        add('已提交：更新快捷键备份')

        add('4/4 推送到 GitHub...')
        rc, out = run_cmd(['git', 'push'], timeout=120)
        if rc != 0:
            add('git push 失败：' + out, 'log-err')
            return {'ok': False, 'log': log, 'status': get_status()}
        add('已推送到 GitHub')

    return {'ok': True, 'log': log, 'status': get_status()}


def do_restore():
    log = []
    def add(msg, cls=''):
        log.append({'text': msg, 'cls': cls})

    add('1/5 尝试从 GitHub 拉取最新备份...')
    rc, out = run_cmd(['git', 'pull', '--ff-only'], timeout=120)
    if rc != 0:
        add('拉取失败或无需拉取，继续使用本地仓库内容')
    else:
        add(out or '仓库已是最新')

    add('2/5 恢复 Keynote 设置备份...')
    kp = BASE_DIR / 'com.apple.Keynote.plist'
    if kp.exists():
        rc, out = run_cmd(['defaults', 'import', 'com.apple.Keynote', 'com.apple.Keynote.plist'])
        if rc != 0:
            add('恢复 Keynote 备份提示：' + out, 'log-err')
    else:
        add('没有 com.apple.Keynote.plist，跳过')

    add('3/5 恢复所有应用的 App 快捷键...')
    rc, out = run_cmd([sys.executable, 'hotkeys-manager.py', '--import', 'my_hotkeys.json', '--force'])
    if rc != 0:
        add('恢复 App 快捷键失败：' + out, 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}
    add('App 快捷键已恢复')

    add('4/5 恢复系统级快捷键...')
    sp = BASE_DIR / 'symbolichotkeys.plist'
    if sp.exists():
        rc, out = run_cmd(['defaults', 'import', 'com.apple.symbolichotkeys', 'symbolichotkeys.plist'])
        if rc != 0:
            add('恢复系统级快捷键提示：' + out, 'log-err')
    else:
        add('没有 symbolichotkeys.plist，跳过')

    add('5/5 刷新系统设置缓存...')
    run_cmd(['killall', 'cfprefsd'])

    add('恢复完成。请退出并重新打开 Keynote 和其他改过快捷键的软件。', 'log-ok')
    add('如果改过系统级快捷键，可能需要注销重新登录或重启电脑才生效。')
    return {'ok': True, 'log': log, 'status': get_status()}


def do_pull():
    log = []
    rc, out = run_cmd(['git', 'pull', '--ff-only'], timeout=120)
    if rc != 0:
        log.append({'text': '拉取失败：' + out, 'cls': 'log-err'})
        return {'ok': False, 'log': log, 'status': get_status()}
    log.append({'text': out or '仓库已是最新', 'cls': ''})
    return {'ok': True, 'log': log, 'status': get_status()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _query(self):
        return parse_qs(urlparse(self.path).query)

    def _authorized(self):
        q = self._query()
        tok = self.headers.get('X-Panel-Token') or (q.get('token', [''])[0])
        return tok == TOKEN

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, ctype):
        p = BASE_DIR / path
        if not p.exists():
            self.send_error(404)
            return
        body = p.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ('/', '/index.html'):
            self.send_file('index.html', 'text/html; charset=utf-8')
            return
        if parsed.path == '/api/health':
            self.send_json({'ok': True})
            return
        if parsed.path == '/api/status':
            if not self._authorized():
                self.send_error(403)
                return
            self.send_json(get_status())
            return
        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == '/api/health':
            self.send_json({'ok': True})
            return

        if path in ('/api/ping', '/api/closing'):
            if not self._authorized():
                self.send_error(403)
                return
            global last_ping, closing_at
            with state_lock:
                if path == '/api/ping':
                    last_ping = time.time()
                    closing_at = None
                else:
                    closing_at = time.time()
            self.send_json({'ok': True})
            return

        if not self._authorized():
            self.send_error(403)
            return

        if path == '/api/refresh':
            self.send_json(get_status())
            return

        if path in ('/api/backup', '/api/restore', '/api/pull'):
            if not op_lock.acquire(blocking=False):
                self.send_json({'ok': False, 'log': ['已有操作正在执行，请稍候'], 'status': get_status()}, 409)
                return
            try:
                if path == '/api/backup':
                    result = do_backup()
                elif path == '/api/restore':
                    result = do_restore()
                else:
                    result = do_pull()
            finally:
                op_lock.release()
            self.send_json(result)
            return

        self.send_error(404)


def watchdog(server):
    global closing_at, last_ping
    while True:
        time.sleep(1)
        with state_lock:
            ct = closing_at
            lp = last_ping
        if ct is not None and time.time() - max(ct, lp) > 5:
            print('\n浏览器标签页已关闭，面板自动退出。')
            try:
                server.shutdown()
            except Exception:
                pass
            break


def try_open_existing_panel():
    if not TOKEN_FILE.exists():
        return False
    try:
        tok = TOKEN_FILE.read_text(encoding='utf-8').strip()
        with urllib.request.urlopen(f'http://127.0.0.1:{PORT}/api/health', timeout=0.8) as r:
            if r.status != 200:
                return False
        webbrowser.open(f'http://127.0.0.1:{PORT}/?token={tok}', new=2)
        print('面板已经在运行，已为你重新打开浏览器。')
        return True
    except Exception:
        return False


def main():
    global PORT
    if '--sync-readme' in sys.argv:
        sync_readme()
        return

    if try_open_existing_panel():
        return

    server = None
    for port in [PORT] + list(range(PORT + 1, PORT + 16)):
        try:
            server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
            PORT = port
            break
        except OSError:
            continue

    if server is None:
        print('没有可用端口，无法启动面板。')
        sys.exit(1)

    TOKEN_FILE.write_text(TOKEN, encoding='utf-8')
    threading.Thread(target=watchdog, args=(server,), daemon=True).start()

    url = f'http://127.0.0.1:{PORT}/?token={TOKEN}'
    print('快捷键面板已启动：' + url)
    print('直接关闭浏览器标签页，几秒后本面板会自动退出。')
    webbrowser.open(url, new=2)

    try:
        server.serve_forever()
    finally:
        try:
            TOKEN_FILE.unlink()
        except Exception:
            pass
        print('面板已退出，可以关闭此终端窗口。')


if __name__ == '__main__':
    main()

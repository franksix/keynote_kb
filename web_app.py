#!/usr/bin/env python3
import json, os, re, sys, time, html, secrets, threading, subprocess, webbrowser
import urllib.request, urllib.error, ssl
from pathlib import Path
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, urlencode

BASE_DIR = Path(__file__).resolve().parent
PORT = 8765
TOKEN_FILE = Path('/tmp/keynote_kb_panel_token.txt')
REPO_URL = 'https://github.com/franksix/keynote_kb'
CONFIG_FILE = Path.home() / '.keynote_kb_config.json'

# GitHub Device Flow：这是公开的 Client ID，不是密钥。需在 GitHub OAuth App 设置里启用 Device Flow。
OAUTH_CLIENT_ID = 'Ov23liC0GEM1RZdSWBHN'
KEYCHAIN_SERVICE = 'keynote_kb_github'
KEYCHAIN_ACCOUNT = 'github_token'
GITHUB_API = 'https://api.github.com'
DEVICE_CODE_URL = 'https://github.com/login/device/code'
DEVICE_TOKEN_URL = 'https://github.com/login/oauth/access_token'
OAUTH_SCOPE = 'repo'

APP_NAMES = {
    'com.apple.Keynote': 'Keynote 讲演.app',
    'NSGlobalDomain': '所有应用程序',
}

TOKEN = secrets.token_urlsafe(16)
state_lock = threading.Lock()
op_lock = threading.Lock()
last_ping = time.time()
closing_at = None
device_state = {}


GIT_CRED_HELPER = '!f(){ echo username=x-access-token; echo password=$GIT_KB_TOKEN; }; f'


def run_cmd(cmd, timeout=120, cwd=None, extra_env=None, stdout_only=False):
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    # 所有 git 命令统一注入令牌：走环境变量，不进命令行参数/URL/配置文件。
    if cmd and cmd[0] == 'git' and not env.get('GIT_KB_TOKEN'):
        tok = keychain_get_token()
        if tok:
            env['GIT_KB_TOKEN'] = tok
    if extra_env:
        env.update(extra_env)
    try:
        p = subprocess.run(
            cmd,
            cwd=str(cwd or BASE_DIR),
            text=True,
            capture_output=True,
            timeout=timeout,
            env=env,
        )
        out = (p.stdout or '').strip() if stdout_only else ((p.stdout or '') + (p.stderr or '')).strip()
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


def read_config():
    if not CONFIG_FILE.exists():
        return {}
    try:
        cfg = json.loads(CONFIG_FILE.read_text(encoding='utf-8'))
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def save_config(updates):
    cfg = read_config()
    cfg.update(updates)
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')


def get_data_dir():
    """数据目录：配置了 data_dir 就用它，否则回退到代码目录（兼容旧流程）。"""
    configured = read_config().get('data_dir')
    if configured:
        p = Path(configured).expanduser()
        if not p.is_absolute():
            p = BASE_DIR / p
        return p.absolute()
    return BASE_DIR


def keychain_get_token():
    rc, out = run_cmd(['security', 'find-generic-password', '-a', KEYCHAIN_ACCOUNT,
                       '-s', KEYCHAIN_SERVICE, '-w'])
    return out.strip() if rc == 0 and out.strip() else ''


def keychain_set_token(token):
    run_cmd(['security', 'add-generic-password', '-a', KEYCHAIN_ACCOUNT,
             '-s', KEYCHAIN_SERVICE, '-w', token, '-U'])
    return keychain_get_token() == token.strip()


def keychain_delete_token():
    run_cmd(['security', 'delete-generic-password', '-a', KEYCHAIN_ACCOUNT,
             '-s', KEYCHAIN_SERVICE])
    return not keychain_get_token()


def git_base():
    """git 命令前缀：有 token 时用 credential helper（token 经环境变量注入，不落地）。
    extraHeader 方案在本机 HTTPS 代理下会失效（git 报 could not read Username），故弃用。"""
    token = keychain_get_token()
    if token:
        return ['git', '-c', 'credential.helper=' + GIT_CRED_HELPER]
    return ['git']


def _github_ssl_context():
    """优先用系统 CA 证书（curl 能通的那套），独立 Python 自带的证书不含 GitHub 根证书。"""
    for cafile in ('/etc/ssl/cert.pem', '/etc/ssl/certs/ca-certificates.crt'):
        if os.path.exists(cafile):
            try:
                return ssl.create_default_context(cafile=cafile)
            except Exception:
                pass
    return ssl.create_default_context()

_GITHUB_OPENER = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=_github_ssl_context())
)
# 降级 opener：仅当本机 HTTPS 代理（如 SteamTools）重签证书、导致校验失败时启用。
# 风险：此时无法验证 GitHub 证书真伪，仅限受信任的本机网络环境使用。
_GITHUB_OPENER_INSECURE = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=ssl._create_unverified_context())
)


def _github_open(req, timeout=20):
    """先严格校验；仅证书校验失败时降级，避免代理环境下完全不可用。"""
    try:
        return _GITHUB_OPENER.open(req, timeout=timeout)
    except urllib.error.URLError as e:
        if 'CERTIFICATE_VERIFY_FAILED' in str(e):
            return _GITHUB_OPENER_INSECURE.open(req, timeout=timeout)
        raise


def github_request(url, payload=None, headers=None, method=None):
    """调用 GitHub API/Device Flow，返回 (status, dict)。"""
    req_headers = {'Accept': 'application/json', 'User-Agent': 'keynote-kb-panel'}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = urlencode(payload).encode('utf-8')
        req_headers['Content-Type'] = 'application/x-www-form-urlencoded'
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with _github_open(req, timeout=20) as resp:
            body = resp.read().decode('utf-8', 'replace')
            try:
                return resp.status, json.loads(body) if body else {}
            except ValueError:
                return resp.status, {'error': 'bad_response', 'raw': body[:200]}
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', 'replace')
        try:
            return e.code, json.loads(body) if body else {}
        except ValueError:
            return e.code, {'error': 'http_error', 'raw': body[:200]}
    except Exception as e:
        return 0, {'error': 'network_error', 'message': str(e)}


def read_hotkeys_json():
    p = get_data_dir() / 'my_hotkeys.json'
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
    p = get_data_dir() / 'README.md'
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


def get_setup_status():
    cfg = read_config()
    client_id = (cfg.get('client_id') or OAUTH_CLIENT_ID or '').strip()
    repo = (cfg.get('repo') or '').strip()
    has_token = bool(keychain_get_token())
    return {
        'client_id_configured': bool(client_id),
        'repo': repo,
        'repo_url': ('https://github.com/' + repo) if repo else '',
        'has_token': has_token,
        'connected': bool(repo and has_token),
        'device_active': bool(device_state.get('device_code')),
    }


def get_status():
    data = read_hotkeys_json()
    data_dir = get_data_dir()
    p = data_dir / 'my_hotkeys.json'
    last_updated = '未知'
    if p.exists():
        last_updated = datetime.fromtimestamp(p.stat().st_mtime).strftime('%Y-%m-%d %H:%M:%S')
    return {
        'ok': True,
        'repo_dir': str(data_dir),
        'data_dir': str(data_dir),
        'repo_url': REPO_URL,
        'last_updated': last_updated,
        'hotkeys': build_hotkeys_list(data),
        'has_symbolic': (data_dir / 'symbolichotkeys.plist').exists(),
        'setup': get_setup_status(),
    }


def keynote_real_pref():
    """Keynote 真实偏好文件路径。卸载旧版后残留的空容器会让 defaults 把
    com.apple.Keynote 重定向到容器里，因此直接读写 ~/Library/Preferences 下的真实文件。"""
    p = Path.home() / 'Library/Preferences/com.apple.Keynote.plist'
    return p if p.is_file() else None


def export_to_data_dir(add):
    """把本机快捷键导出到数据目录，返回是否成功。"""
    data_dir = get_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    add('导出 App 自定义快捷键...')
    rc, out = run_cmd([
        sys.executable, str(BASE_DIR / 'hotkeys-manager.py'),
        '--export', str(data_dir / 'my_hotkeys.json'),
    ])
    if rc != 0:
        add('导出 App 快捷键失败：' + out, 'log-err')
        return False
    add('已导出 my_hotkeys.json')

    add('导出 Keynote 设置备份...')
    real_kp = keynote_real_pref()
    if real_kp:
        import shutil
        shutil.copy2(real_kp, data_dir / 'com.apple.Keynote.plist')
        add('已导出 Keynote 设置备份')
    else:
        rc, out = run_cmd(['defaults', 'export', 'com.apple.Keynote', str(data_dir / 'com.apple.Keynote.plist')])
        if rc != 0:
            add('导出 Keynote 备份提示：' + out, 'log-err')

    add('导出系统级快捷键...')
    sp = data_dir / 'symbolichotkeys.plist'
    rc, out = run_cmd(['defaults', 'export', 'com.apple.symbolichotkeys', str(sp)])
    if rc != 0:
        if sp.exists():
            sp.unlink()
        add('未发现可导出的系统级快捷键，已跳过')
    else:
        add('已导出 symbolichotkeys.plist')
    return True


def import_from_data_dir(add):
    """把数据目录里的文件写回本机，返回是否成功。"""
    data_dir = get_data_dir()
    add('恢复 Keynote 设置备份...')
    kp = data_dir / 'com.apple.Keynote.plist'
    real_kp = keynote_real_pref()
    if kp.exists() and real_kp:
        import shutil
        shutil.copy2(kp, real_kp)
        add('已恢复 Keynote 设置备份')
    elif kp.exists():
        rc, out = run_cmd(['defaults', 'import', 'com.apple.Keynote', str(kp)])
        if rc != 0:
            add('恢复 Keynote 备份提示：' + out, 'log-err')
    else:
        add('没有 com.apple.Keynote.plist，跳过')

    add('恢复所有应用的 App 快捷键...')
    hj = data_dir / 'my_hotkeys.json'
    if hj.exists():
        rc, out = run_cmd([
            sys.executable, str(BASE_DIR / 'hotkeys-manager.py'),
            '--import', str(hj), '--force',
        ])
        if rc != 0:
            add('恢复 App 快捷键失败：' + out, 'log-err')
            return False
        add('App 快捷键已恢复')
    else:
        add('没有 my_hotkeys.json，跳过')

    add('恢复系统级快捷键...')
    sp = data_dir / 'symbolichotkeys.plist'
    if sp.exists():
        rc, out = run_cmd(['defaults', 'import', 'com.apple.symbolichotkeys', str(sp)])
        if rc != 0:
            add('恢复系统级快捷键提示：' + out, 'log-err')
    else:
        add('没有 symbolichotkeys.plist，跳过')

    add('刷新系统设置缓存...')
    run_cmd(['killall', 'cfprefsd'])
    add('恢复完成。请退出并重新打开 Keynote 和其他改过快捷键的软件。', 'log-ok')
    add('如果改过系统级快捷键，可能需要注销重新登录或重启电脑才生效。')
    return True


def do_backup():
    log = []
    def add(msg, cls=''):
        log.append({'text': msg, 'cls': cls})

    data_dir = get_data_dir()
    add('1/4 导出本机快捷键...')
    if not export_to_data_dir(add):
        return {'ok': False, 'log': log, 'status': get_status()}

    add('2/4 更新 README 中的快捷键清单...')
    sync_readme()
    add('README 已更新')

    add('3/4 检查并提交 Git 更改...')
    rc, out = run_cmd(git_base() + ['add', '.'], cwd=data_dir)
    if rc != 0:
        add('git add 失败：' + out, 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}

    rc_diff, _ = run_cmd(git_base() + ['diff', '--cached', '--quiet'], cwd=data_dir)
    if rc_diff == 0:
        add('没有新的文件变化，无需提交')
    else:
        rc, out = run_cmd(git_base() + ['commit', '-m', '更新快捷键备份'], cwd=data_dir)
        if rc != 0:
            add('git commit 失败：' + out, 'log-err')
            return {'ok': False, 'log': log, 'status': get_status()}
        add('已提交：更新快捷键备份')

        add('4/4 推送到 GitHub...')
        rc, out = run_cmd(git_base() + ['push'], timeout=120, cwd=data_dir)
        if rc != 0:
            add('git push 失败：' + out, 'log-err')
            return {'ok': False, 'log': log, 'status': get_status()}
        add('已推送到 GitHub')

    return {'ok': True, 'log': log, 'status': get_status()}


def do_restore():
    log = []
    def add(msg, cls=''):
        log.append({'text': msg, 'cls': cls})

    data_dir = get_data_dir()
    add('1/2 尝试从 GitHub 拉取最新备份...')
    rc, out = run_cmd(git_base() + ['pull', '--ff-only'], timeout=120, cwd=data_dir)
    if rc != 0:
        add('拉取失败或无需拉取，继续使用本地数据目录内容')
    else:
        add(out or '仓库已是最新')

    add('2/2 从数据目录写回本机...')
    if not import_from_data_dir(add):
        return {'ok': False, 'log': log, 'status': get_status()}
    return {'ok': True, 'log': log, 'status': get_status()}


def do_pull():
    log = []
    rc, out = run_cmd(git_base() + ['pull', '--ff-only'], timeout=120, cwd=get_data_dir())
    if rc != 0:
        log.append({'text': '拉取失败：' + out, 'cls': 'log-err'})
        return {'ok': False, 'log': log, 'status': get_status()}
    log.append({'text': out or '仓库已是最新', 'cls': ''})
    return {'ok': True, 'log': log, 'status': get_status()}


def parse_repo(raw):
    """把 owner/repo 或 GitHub 仓库 URL 归一化为 owner/repo。"""
    s = (raw or '').strip().rstrip('/')
    if not s:
        return ''
    if 'github.com/' in s:
        s = s.split('github.com/', 1)[1]
    if s.endswith('.git'):
        s = s[:-4]
    parts = [p for p in s.split('/') if p]
    if len(parts) >= 2:
        return parts[0] + '/' + parts[1]
    return ''


def device_start():
    """向 GitHub 申请 device code 和 user code。"""
    client_id = (read_config().get('client_id') or OAUTH_CLIENT_ID or '').strip()
    if not client_id:
        return {'ok': False, 'error': '尚未配置 OAuth App 的 Client ID'}
    status, data = github_request(DEVICE_CODE_URL, {
        'client_id': client_id,
        'scope': OAUTH_SCOPE,
    })
    if status != 200 or not data.get('device_code'):
        return {'ok': False, 'error': data.get('error_description') or data.get('error') or '申请授权码失败'}
    with state_lock:
        device_state.clear()
        device_state.update({
            'device_code': data['device_code'],
            'client_id': client_id,
            'interval': max(int(data.get('interval', 5)), 5),
            'expires_at': time.time() + int(data.get('expires_in', 900)),
        })
    return {
        'ok': True,
        'user_code': data.get('user_code', ''),
        'verification_uri': data.get('verification_uri', 'https://github.com/login/device'),
        'expires_in': int(data.get('expires_in', 900)),
        'interval': device_state['interval'],
    }


def device_poll():
    """轮询一次授权状态。返回 status: pending / authorized / expired / denied / error。"""
    with state_lock:
        st = dict(device_state)
    if not st.get('device_code'):
        return {'ok': False, 'status': 'error', 'error': '尚未开始授权，请先获取验证码'}
    if time.time() > st['expires_at']:
        with state_lock:
            device_state.clear()
        return {'ok': False, 'status': 'expired', 'error': '验证码已过期，请重新开始'}
    status, data = github_request(DEVICE_TOKEN_URL, {
        'client_id': st['client_id'],
        'device_code': st['device_code'],
        'grant_type': 'urn:ietf:params:oauth:grant-type:device_code',
    })
    if status == 200 and data.get('access_token'):
        token = data['access_token'].strip()
        if not keychain_set_token(token):
            return {'ok': False, 'status': 'error', 'error': '令牌已获取但写入系统钥匙串失败'}
        with state_lock:
            device_state.clear()
        return {'ok': True, 'status': 'authorized', 'scope': data.get('scope', '')}
    err = data.get('error', '')
    if err == 'authorization_pending':
        return {'ok': True, 'status': 'pending'}
    if err == 'slow_down':
        with state_lock:
            device_state['interval'] = device_state.get('interval', 5) + 5
        return {'ok': True, 'status': 'pending', 'interval': device_state['interval']}
    if err == 'expired_token':
        with state_lock:
            device_state.clear()
        return {'ok': False, 'status': 'expired', 'error': '验证码已过期，请重新开始'}
    if err == 'access_denied':
        with state_lock:
            device_state.clear()
        return {'ok': False, 'status': 'denied', 'error': '你已拒绝授权'}
    if err == 'device_flow_disabled':
        return {'ok': False, 'status': 'error', 'error': '该 OAuth App 未启用 Device Flow，请在 GitHub 应用设置里开启'}
    return {'ok': False, 'status': 'error', 'error': data.get('error_description') or err or '轮询失败'}


def setup_verify():
    """校验令牌与私有仓库，并把本地数据目录初始化为可推送的 git 仓库。"""
    log = []
    def add(msg, cls=''):
        log.append({'text': msg, 'cls': cls})

    repo = parse_repo(read_config().get('repo'))
    if not repo:
        add('请先填写私有仓库地址（owner/repo）', 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}
    token = keychain_get_token()
    if not token:
        add('请先完成 GitHub 授权', 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}

    add('1/4 验证 GitHub 令牌...')
    status, user = github_request(GITHUB_API + '/user', headers={
        'Authorization': 'Bearer ' + token,
        'Accept': 'application/vnd.github+json',
    })
    if status != 200 or not user.get('login'):
        add('令牌无效：' + str(user.get('message') or status), 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}
    add('已验证账号：' + user['login'])

    add('2/4 验证仓库存在且为私有...')
    status, info = github_request(GITHUB_API + '/repos/' + repo, headers={
        'Authorization': 'Bearer ' + token,
        'Accept': 'application/vnd.github+json',
    })
    if status != 200:
        add('无法访问仓库：' + str(info.get('message') or status), 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}
    if not info.get('private'):
        add('仓库必须是私有仓库，请到 GitHub 设置里改为 Private', 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}
    add('已确认私有仓库：' + repo)

    data_dir = get_data_dir()
    add('3/4 初始化本地数据目录...')
    data_dir.mkdir(parents=True, exist_ok=True)
    rc, _ = run_cmd(['git', 'rev-parse', '--is-inside-work-tree'], cwd=data_dir)
    if rc != 0:
        rc, out = run_cmd(['git', 'init'], cwd=data_dir)
        if rc != 0:
            add('git init 失败：' + out, 'log-err')
            return {'ok': False, 'log': log, 'status': get_status()}
    run_cmd(['git', 'config', 'user.name', user['login']], cwd=data_dir)
    run_cmd(['git', 'config', 'user.email', user['login'] + '@users.noreply.github.com'], cwd=data_dir)
    remote = 'https://github.com/' + repo + '.git'
    rc, out = run_cmd(['git', 'remote', 'add', 'origin', remote], cwd=data_dir)
    if rc != 0:
        run_cmd(['git', 'remote', 'set-url', 'origin', remote], cwd=data_dir)
    add('本地目录已就绪：' + str(data_dir))

    add('4/4 首次导出并推送到私有仓库...')
    if not export_to_data_dir(add):
        return {'ok': False, 'log': log, 'status': get_status()}
    sync_readme()
    run_cmd(git_base() + ['add', '.'], cwd=data_dir)
    rc, out = run_cmd(git_base() + ['commit', '-m', '初始化快捷键备份'], cwd=data_dir)
    if rc != 0 and 'nothing to commit' not in out:
        add('git commit 提示：' + out, 'log-err')
    rc, out = run_cmd(git_base() + ['push', '-u', 'origin', 'HEAD'], timeout=120, cwd=data_dir)
    if rc != 0:
        add('首次推送失败：' + out, 'log-err')
        return {'ok': False, 'log': log, 'status': get_status()}
    add('已推送到私有仓库：' + remote)

    save_config({'repo': repo, 'connected': True})
    add('云同步已连接完成', 'log-ok')
    return {'ok': True, 'log': log, 'status': get_status()}


def setup_disconnect():
    log = []
    def add(msg, cls=''):
        log.append({'text': msg, 'cls': cls})
    add('正在断开云同步...')
    keychain_delete_token()
    with state_lock:
        device_state.clear()
    save_config({'repo': '', 'connected': False})
    add('已清除本机令牌和仓库配置（远端仓库未被删除）', 'log-ok')
    return {'ok': True, 'log': log, 'status': get_status()}


def pick_directory():
    """调用 macOS 原生文件夹选择框，返回用户选中的路径；取消返回空。
    只取 stdout：osascript 的 stderr 可能混入 mach port 报错，曾被误当成目录名建文件夹。"""
    script = 'POSIX path of (choose folder with prompt "选择用于存放快捷键备份的本地文件夹")'
    rc, out = run_cmd(['osascript', '-e', script], timeout=120, stdout_only=True)
    if rc != 0 or not out:
        return ''
    # 校验必须是存在的绝对路径，拦住任何混入的杂讯
    p = Path(out).expanduser()
    if not p.is_absolute() or not p.is_dir():
        return ''
    return str(p)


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
        if parsed.path == '/api/setup/status':
            if not self._authorized():
                self.send_error(403)
                return
            self.send_json(get_setup_status())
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

        if path in ('/api/setup/status', '/api/setup/pick-dir'):
            if path == '/api/setup/pick-dir':
                self.send_json({'ok': True, 'path': pick_directory()})
            else:
                self.send_json(get_setup_status())
            return

        if path in ('/api/setup/client-id', '/api/setup/data-dir', '/api/setup/repo'):
            try:
                length = int(self.headers.get('Content-Length', '0'))
            except ValueError:
                length = 0
            try:
                payload = json.loads(self.rfile.read(length).decode('utf-8')) if length else {}
            except Exception:
                self.send_json({'ok': False, 'error': '请求格式错误'})
                return
            value = str(payload.get('value', '')).strip()
            if path == '/api/setup/client-id':
                if not value:
                    self.send_json({'ok': False, 'error': 'Client ID 不能为空'})
                    return
                save_config({'client_id': value})
            elif path == '/api/setup/data-dir':
                if not value:
                    self.send_json({'ok': False, 'error': '目录不能为空'})
                    return
                p = Path(value).expanduser().absolute()
                try:
                    p.mkdir(parents=True, exist_ok=True)
                except Exception as e:
                    self.send_json({'ok': False, 'error': '无法创建目录：' + str(e)})
                    return
                save_config({'data_dir': str(p)})
                value = str(p)
            else:
                repo = parse_repo(value)
                if not repo:
                    self.send_json({'ok': False, 'error': '请输入 owner/repo 或仓库 URL'})
                    return
                save_config({'repo': repo, 'connected': False})
                value = repo
            self.send_json({'ok': True, 'value': value, 'setup': get_setup_status()})
            return

        if path in ('/api/setup/device/start', '/api/setup/device/poll'):
            if path == '/api/setup/device/start':
                self.send_json(device_start())
            else:
                self.send_json(device_poll())
            return

        if path in ('/api/setup/verify', '/api/setup/disconnect'):
            if not op_lock.acquire(blocking=False):
                self.send_json({'ok': False, 'log': [{'text': '已有操作正在执行，请稍候', 'cls': 'log-err'}], 'status': get_status()}, 409)
                return
            try:
                result = setup_verify() if path == '/api/setup/verify' else setup_disconnect()
            finally:
                op_lock.release()
            self.send_json(result)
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

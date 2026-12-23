#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""从本机 Chrome / Edge 直接解出微博 Cookie（浏览器需退出）。

为什么需要它
------------
微博在 `.weibo.com` 和 `.weibo.cn` 上各有一份 SUB/SUBP，**值不同**：
  · 榜单接口（weibo.com/ajax/statuses/{分类}）要 weibo.com 那份
  · 搜索接口（m.weibo.cn/api/container/...）要 weibo.cn 那份（且需 _T_WM）
手工从 DevTools 复制只能拿到一个域，另一个域永远"未登录"。
本脚本一次拿全，分别写成：
    config/cookie.txt          ← 榜单用（web 域）
    config/cookie_mobile.txt   ← 搜索用（mobile 域）

安全约束（踩过的坑）
--------------------
1. **必须先彻底退出浏览器**，否则 Windows 独占锁住 Cookies 数据库。
2. **验证不通过绝不写文件**：`/ajax/statuses/hot_band` 匿名也能返回 band_list，
   曾经据此误判"通过"，把原本能用的 cookie.txt 覆盖成空文件。
   现在改用 `/ajax/statuses/entertainment` —— 它未登录时 band_list 为空。
3. 头里没有任何 weibo Cookie 时直接报错退出，不写任何文件。

用法
----
    .venv/Scripts/python.exe scripts/grab_browser_cookie.py
    .venv/Scripts/python.exe scripts/grab_browser_cookie.py --browser edge
    .venv/Scripts/python.exe scripts/grab_browser_cookie.py --list   # 只看不发请求
"""
import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decrypt_profile_cookies as D  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_WEB = os.path.join(ROOT, 'config', 'cookie.txt')
OUT_MOBILE = os.path.join(ROOT, 'config', 'cookie_mobile.txt')

BROWSERS = {
    'chrome': ('Chrome', os.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\User Data')),
    'edge': ('Edge', os.path.expandvars(r'%LOCALAPPDATA%\Microsoft\Edge\User Data')),
}


def read_cookies(root, tag):
    src = os.path.join(root, 'Default', 'Network', 'Cookies')
    if not os.path.exists(src):
        src = os.path.join(root, 'Default', 'Cookies')
    if not os.path.exists(src):
        raise FileNotFoundError(f'找不到 Cookies：{src}')
    tmp = os.path.join(tempfile.gettempdir(), f'wb_ck_{tag}.db')
    try:
        os.remove(tmp)
    except OSError:
        pass
    try:
        with open(src, 'rb') as fi, open(tmp, 'wb') as fo:
            shutil.copyfileobj(fi, fo)
    except PermissionError:
        raise PermissionError(f'{tag} 正在运行，Cookies 数据库被独占锁住'
                              f'（请彻底退出 {tag} 后重试）')
    con = sqlite3.connect(tmp)
    con.text_factory = bytes          # encrypted_value 是 BLOB，不能按文本解码
    rows = con.execute('SELECT host_key,name,encrypted_value,path,is_httponly,'
                       'is_secure,expires_utc FROM cookies').fetchall()
    con.close()
    try:
        os.remove(tmp)
    except OSError:
        pass

    key = D.load_key(root)
    out, failed, v20 = [], 0, 0
    for host, name, enc, path, hi, sec, exp in rows:
        host = host.decode('utf-8', 'ignore') if isinstance(host, bytes) else host
        name = name.decode('utf-8', 'ignore') if isinstance(name, bytes) else name
        raw = bytes(enc or b'')
        if raw[:3] == b'v20':
            v20 += 1
        v = D.decrypt_value(raw, key)
        if v is None:
            failed += 1
            continue
        out.append({'domain': host, 'name': name, 'value': v,
                    'path': (path.decode('utf-8', 'ignore')
                             if isinstance(path, bytes) else path) or '/',
                    'httpOnly': bool(hi), 'secure': bool(sec)})
    print(f'  解密 {len(out)} 条（失败 {failed} 条，其中 v20 App-Bound {v20} 条）')
    return out


def test_band(h):
    """分类榜未登录时 band_list 为空，是可靠的登录态判据。"""
    from curl_cffi import requests as creq
    r = creq.get('https://weibo.com/ajax/statuses/entertainment',
                 headers={'Cookie': h, 'Referer': 'https://weibo.com/'},
                 impersonate='chrome', timeout=15)
    if not r.text.strip().startswith('{'):
        return 0, f'非JSON({len(r.text)})'
    j = r.json()
    return len((j.get('data') or {}).get('band_list') or []), f"ok={j.get('ok')}"


def test_search(h):
    from curl_cffi import requests as creq
    q = urllib.parse.quote('微博')
    u = ('https://m.weibo.cn/api/container/getIndex?containerid='
         f'100103type%3D1%26q%3D{q}')
    r = creq.get(u, headers={'Cookie': h, 'Referer': 'https://m.weibo.cn/',
                             'X-Requested-With': 'XMLHttpRequest',
                             'MWeibo-Pwa': '1'},
                 impersonate='chrome', timeout=15)
    if not r.text.strip().startswith('{'):
        return -1, f'HTML({len(r.text)})'
    j = r.json()
    return j.get('ok'), f"cards={len((j.get('data') or {}).get('cards') or [])}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--browser', choices=['auto', 'chrome', 'edge'], default='auto')
    ap.add_argument('--list', action='store_true', help='只列字段，不验证不写文件')
    args = ap.parse_args()

    order = ['chrome', 'edge'] if args.browser == 'auto' else [args.browser]
    best = None
    for b in order:
        name, root = BROWSERS[b]
        if not os.path.isdir(root):
            continue
        print(f'=== {name} ===')
        try:
            ck = read_cookies(root, name)
        except PermissionError as e:
            print('  ✗', e)
            continue
        except Exception as e:                       # noqa: BLE001
            print('  ✗ 读取失败:', type(e).__name__, e)
            continue
        wb = [c for c in ck if 'weibo' in (c['domain'] or '')]
        print(f'  微博域 {len(wb)} 条')
        for dom in sorted(set(c['domain'] for c in wb)):
            names = sorted(c['name'] for c in wb if c['domain'] == dom)
            print(f'    {dom:16s} {len(names):2d}: {", ".join(names[:14])}')
        if wb and (best is None or len(wb) > len(best[2])):
            best = (name, ck, wb)
        print()

    if not best:
        print('没有在任何浏览器里找到微博 Cookie。')
        print('  → 确认登录的是哪个浏览器，并彻底退出后再跑；或用 --browser edge 指定。')
        return 2

    name, cookies, wb = best
    h_web = D.build_header(cookies, 'weibo.com')
    h_mob = D.build_header(cookies, 'm.weibo.cn')

    if args.list:
        for tag, h in [('web', h_web), ('mobile', h_mob)]:
            keys = set(p.split('=', 1)[0] for p in h.split('; '))
            print(f'[{tag}] {len(keys)} 字段 len={len(h)} '
                  f'_T_WM={"Y" if "_T_WM" in keys else "N"} '
                  f'MLOGIN={"Y" if "MLOGIN" in keys else "N"}')
        return 0

    print(f'来源浏览器：{name}')
    print('验证榜单接口（分类榜，未登录必为空）…')
    try:
        n, info = test_band(h_web)
        print(f'  web 头 → band_list={n} {info}' + ('  ✓' if n else '  ✗'))
    except Exception as e:                           # noqa: BLE001
        n = 0
        print('  ✗ 异常:', type(e).__name__, e)

    print('验证搜索接口 …')
    try:
        ok, info = test_search(h_mob)
        print(f'  mobile 头 → ok={ok} {info}' + ('  ✓' if ok == 1 else '  ✗'))
    except Exception as e:                           # noqa: BLE001
        ok = -1
        print('  ✗ 异常:', type(e).__name__, e)

    if n and h_web.strip():
        with open(OUT_WEB, 'w', encoding='utf-8') as f:
            f.write(h_web + '\n')
        print(f'\n已写入 {OUT_WEB}（{len(h_web)} 字符）')
    else:
        print('\n榜单头无效 → 不写文件，保留原 cookie.txt')

    if ok == 1 and h_mob.strip():
        with open(OUT_MOBILE, 'w', encoding='utf-8') as f:
            f.write(h_mob + '\n')
        print(f'已写入 {OUT_MOBILE}（{len(h_mob)} 字符）')
    else:
        print('搜索头无效 → 未写 cookie_mobile.txt')

    return 0 if (n and ok == 1) else 1


if __name__ == '__main__':
    sys.exit(main())

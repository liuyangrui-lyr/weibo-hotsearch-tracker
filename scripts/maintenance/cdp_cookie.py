# -*- coding: utf-8 -*-
"""通过 CDP 从运行中的 Edge 取 Cookie（浏览器自己解密，绕过 v20 App-Bound）。"""
import json, sys, urllib.request
import websocket

def cdp(ws_url, method, params=None, timeout=15):
    ws = websocket.create_connection(ws_url, timeout=timeout,
                                     suppress_origin=True)
    try:
        ws.send(json.dumps({'id': 1, 'method': method, 'params': params or {}}))
        for _ in range(50):
            msg = json.loads(ws.recv())
            if msg.get('id') == 1:
                return msg
    finally:
        ws.close()
    return {'error': 'no response'}


ver = json.load(urllib.request.build_opener(
    urllib.request.ProxyHandler({})).open(
        'http://127.0.0.1:9222/json/version', timeout=10))
ws_url = ver['webSocketDebuggerUrl']
print('浏览器:', ver.get('Browser'))

resp = cdp(ws_url, 'Storage.getCookies')
if 'error' in resp or 'result' not in resp:
    print('CDP 取 Cookie 失败:', resp)
    sys.exit(1)

cookies = resp['result']['cookies']
print('Cookie 总数:', len(cookies))

wb = [c for c in cookies if 'weibo' in (c.get('domain') or '')]
print('微博域:', len(wb))
doms = {}
for c in wb:
    doms.setdefault(c['domain'], []).append(c['name'])
for d, names in sorted(doms.items()):
    print(f'  {d:16s} {len(names):2d}: {", ".join(sorted(names)[:14])}')

json.dump(cookies, open('_cdp_cookies.json', 'w', encoding='utf-8'),
          ensure_ascii=False)
print('\n已保存 _cdp_cookies.json')

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""补抓正文 + 图片链接（HTML 版）—— 不依赖登录态 JSON API。

背景
----
`s.weibo.com/ajax/search/all` 需要真登录态（缺 _T_WM 就回 ok:-100）。
但 **网页版搜索页** `s.weibo.com/weibo?q=...` 访客也能打开，一次返回 10~16 条
微博正文，且正文里带 `wx1.sinaimg.cn/orj360/...` 图片链接。

所以本脚本用 HTML 解析代替 JSON API，现有 Cookie 即可补正文和图片。

并行安全
--------
· 每个话题只发 1 个请求，间隔 3~5 秒随机；
· 与 30 分钟一轮的热度采集（每轮 6 请求）不冲突；
· `--limit` 控制单次跑多少，跑完即退，可反复运行（自动跳过已补的）。

用法
----
    # 看缺口
    .venv/Scripts/python.exe scripts/backfill_posts_html.py --dry-run

    # 小批量试 5 个
    .venv/Scripts/python.exe scripts/backfill_posts_html.py --limit 5

    # 正式补 200 个
    .venv/Scripts/python.exe scripts/backfill_posts_html.py --limit 200
"""
import argparse
import html as htmllib
import os
import random
import re
import sqlite3
import sys
import time
import urllib.parse
from datetime import datetime

from curl_cffi import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, 'data', 'multi_boards.db')
COOKIE = os.path.join(ROOT, 'config', 'cookie.txt')

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')

RE_CARD = re.compile(r'<div class="card-wrap"')
RE_MID = re.compile(r'mid=(\d{10,})|mid="(\d{10,})"')
RE_UID = re.compile(r'uid=(\d+)')
RE_NAME = re.compile(r'<a class="name"[^>]*>([^<]+)</a>')
RE_TEXT = re.compile(r'<p class="txt"[^>]*>(.*?)</p>', re.S)
RE_PIC = re.compile(r'https://wx\d\.sinaimg\.cn/[^\s"\']+?\.(?:jpg|jpeg|png|gif)')
RE_FROM = re.compile(r'<div class="from">(.*?)</div>', re.S)
RE_REGION = re.compile(r'发布于\s*([^<\s]{2,10})')
RE_FWD = re.compile(r'action-type="feed_list_forward".*?</a>', re.S)
RE_CMT = re.compile(r'action-type="feed_list_comment".*?</a>', re.S)
RE_LIKE = re.compile(r'class="woo-like-count">([\d,]+)</span>')


def load_cookie():
    txt = open(COOKIE, encoding='utf-8').read().strip()
    if not txt:
        sys.exit('config/cookie.txt 是空的')
    return txt


def clean(s):
    s = re.sub(r'<[^>]+>', '', s)
    s = htmllib.unescape(s)
    return re.sub(r'\s+', ' ', s).strip()


def first_num(s):
    m = re.search(r'(\d[\d,]*)', s)
    return int(m.group(1).replace(',', '')) if m else 0


def parse_cards(html):
    """把搜索页切成一张张卡片，逐个解析。"""
    parts = RE_CARD.split(html)[1:]
    out = []
    for chunk in parts:
        chunk = chunk[:60000]
        m = RE_TEXT.search(chunk)
        if not m:
            continue
        text = clean(m.group(1))
        if not text:
            continue

        mid = ''
        mm = RE_MID.search(chunk)
        if mm:
            mid = mm.group(1) or mm.group(2) or ''
        uid = (RE_UID.search(chunk).group(1) if RE_UID.search(chunk) else '')
        nm = RE_NAME.search(chunk)
        screen_name = clean(nm.group(1)) if nm else ''

        pics, seen = [], set()
        for u in RE_PIC.findall(chunk):
            if u not in seen:
                seen.add(u)
                pics.append(u)

        act = chunk
        i = act.find('card-act')
        if i > 0:
            act = act[i:i + 3000]

        def tail_num(pat):
            """取 <a ...></span> 数字 </a> 尾部那个计数。"""
            m = pat.search(act)
            if not m:
                return 0
            seg = m.group(0)
            if '</span>' in seg:
                seg = seg[seg.rfind('</span>') + 7:]
            else:
                seg = re.sub(r'\w+="[^"]*"', ' ', seg)
            return first_num(clean(seg))

        reposts = tail_num(RE_FWD)
        comments = tail_num(RE_CMT)
        lm = RE_LIKE.search(act)
        attitudes = int(lm.group(1).replace(',', '')) if lm else 0

        frm = RE_FROM.search(chunk)
        from_txt = clean(frm.group(1)) if frm else ''
        created_at = from_txt[:40]
        rg = RE_REGION.search(chunk)
        region = f'发布于 {rg.group(1)}' if rg else ''

        out.append({
            'mid': mid, 'text': text, 'screen_name': screen_name, 'user_id': uid,
            'created_at': created_at, 'reposts_count': reposts,
            'comments_count': comments, 'attitudes_count': attitudes,
            'region_name': region, 'pics': '|'.join(pics[:5]),
        })
    return out


def search_html(session, cookie, word, page=1):
    url = 'https://s.weibo.com/weibo'
    params = {'q': word, 'Refer': 'weibo_search'}
    if page > 1:
        params['page'] = page
    r = session.get(url, params=params, headers={
        'Cookie': cookie, 'User-Agent': UA,
        'Referer': 'https://s.weibo.com/',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9',
    }, impersonate='chrome', timeout=30)
    return r


def missing_queue(conn, mode, limit):
    cond = ("(p.topic_id IS NULL OR p.pics IS NULL OR p.pics='')"
            if mode == 'all' else "p.topic_id IS NULL")
    sql = ("SELECT t.topic_id, t.word, t.board_id, t.first_seen_ts "
           "FROM topics t LEFT JOIN topic_posts p ON p.topic_id = t.topic_id "
           f"WHERE {cond} ORDER BY t.first_seen_ts DESC LIMIT ?")
    return conn.execute(sql, (limit,)).fetchall()


def count_missing(conn, mode):
    cond = ("(p.topic_id IS NULL OR p.pics IS NULL OR p.pics='')"
            if mode == 'all' else "p.topic_id IS NULL")
    return conn.execute(
        "SELECT COUNT(*) FROM topics t LEFT JOIN topic_posts p "
        f"ON p.topic_id=t.topic_id WHERE {cond}").fetchone()[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=50)
    ap.add_argument('--mode', choices=['empty', 'all'], default='empty')
    ap.add_argument('--min-delay', type=float, default=3.0)
    ap.add_argument('--max-delay', type=float, default=5.0)
    ap.add_argument('--min-attitudes', type=int, default=0)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    conn = sqlite3.connect(DB)
    total = count_missing(conn, args.mode)
    print(f'缺正文话题（mode={args.mode}）：{total} 个')

    if args.dry_run:
        rows = missing_queue(conn, args.mode, args.limit)
        print(f'本次将处理 {len(rows)} 个：')
        for tid, word, bid, ts in rows[:15]:
            print(f'  · {word[:32]}')
        if len(rows) > 15:
            print(f'  … 其余 {len(rows) - 15} 个')
        print('\n（--dry-run，未发任何请求）')
        return 0

    rows = missing_queue(conn, args.mode, args.limit)
    if not rows:
        print('没有需要补的话题，收工。')
        return 0

    cookie = load_cookie()
    s = requests.Session()
    now = lambda: datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    ok = withpic = empty = failed = 0
    started = time.time()
    reqs = 0

    for i, (tid, word, bid, ts) in enumerate(rows, 1):
        try:
            r = search_html(s, cookie, word)
            reqs += 1
        except Exception as exc:
            failed += 1
            print(f'[{i}/{len(rows)}] 网络异常 {type(exc).__name__}  {word[:20]}')
            time.sleep(args.max_delay)
            continue

        if r.status_code in (418, 432, 403):
            print(f'\n⛔ HTTP {r.status_code} 被风控，立即停止（已补的已入库）')
            return 2
        if 'passport.weibo.com' in r.text and 'card-wrap' not in r.text:
            print(f'\n⛔ 登录墙，立即停止（已补的已入库）')
            return 2

        cards = parse_cards(r.text)
        if args.min_attitudes:
            cards = [c for c in cards if c['attitudes_count'] >= args.min_attitudes]
        if not cards:
            conn.execute(
                'INSERT OR REPLACE INTO topic_posts(topic_id,board_id,word,'
                'prefer_fallback,crawled_at) VALUES(?,?,?,1,?)',
                (tid, bid, word, now()))
            conn.commit()
            empty += 1
            print(f'[{i}/{len(rows)}] 空   {word[:24]}')
        else:
            # 优先带图的，其次看点赞（补图是主要目的）
            best = max(cards, key=lambda c: (bool(c['pics']), c['attitudes_count']))
            conn.execute(
                'INSERT OR REPLACE INTO topic_posts(topic_id,board_id,word,mid,text,'
                'screen_name,user_id,created_at,reposts_count,comments_count,'
                'attitudes_count,region_name,source,pics,prefer_fallback,crawled_at) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)',
                (tid, bid, word, best['mid'], best['text'], best['screen_name'],
                 best['user_id'], best['created_at'], best['reposts_count'],
                 best['comments_count'], best['attitudes_count'],
                 best['region_name'], '', best['pics'], now()))
            conn.commit()
            ok += 1
            has = bool(best['pics'])
            withpic += 1 if has else 0
            print(f'[{i}/{len(rows)}] {"图" if has else "文"}   {word[:24]}'
                  f'  (候选 {len(cards)}, 赞 {best["attitudes_count"]},'
                  f' 评 {best["comments_count"]}, 图 {best["pics"].count("|") + 1 if has else 0})')

        time.sleep(random.uniform(args.min_delay, args.max_delay))

    dur = (time.time() - started) / 60
    print(f'\n完成：正文 {ok} 条（带图 {withpic}），空 {empty}，失败 {failed}，'
          f'请求 {reqs}，耗时 {dur:.1f} 分')
    print('下一步：scripts/fetch_boards_pics.py --max-per-event 5')
    return 0


if __name__ == '__main__':
    sys.exit(main())

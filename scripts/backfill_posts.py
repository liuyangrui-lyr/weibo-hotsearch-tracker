#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""补抓正文（进而补图）—— 独立于定时采样，可与热度采集并行。

用途
----
`multi_board_tracker.py --no-post` 跑过的轮次里，话题只有热度、没有正文，
于是 `topic_posts.pics` 为空 → 图片无从下载。本脚本挑出「缺正文」的话题，
按关键词重新搜索、取最热一条写入 `topic_posts`，之后即可跑
`fetch_boards_pics.py` 下载图片。

并行安全
--------
· 默认每个话题 2 个请求（搜索 + 正文），请求间隔由 Fetcher 控制在 3~5.5 秒；
· `--limit` 控制单次跑多少个话题，跑完即退，随时可再跑（自动跳过已补的）；
· 一旦命中登录墙 / 432 / 搜索熔断 → **立即停止并退出码 2**，绝不硬冲，
  避免把同一账号的定时采样一起带崩；
· 每次运行单独写 `logs/backfill_YYYYmmdd_HHMM.log`。

用法
----
    # 先看还缺多少（不发请求）
    .venv/Scripts/python.exe scripts/backfill_posts.py --dry-run

    # 小批量试跑 20 个
    .venv/Scripts/python.exe scripts/backfill_posts.py --limit 20

    # 正式补 300 个
    .venv/Scripts/python.exe scripts/backfill_posts.py --limit 300
"""
import argparse
import os
import sqlite3
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from event_crawler import (Blocked, EmptyResult, Fetcher, LoginWallBlocked,  # noqa: E402
                           ThrottleBlocked, discover_search, fetch_post)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, 'data', 'multi_boards.db')
COOKIE = os.path.join(ROOT, 'config', 'cookie.txt')


def load_cookie():
    if not os.path.exists(COOKIE):
        sys.exit(f'找不到 {COOKIE}')
    txt = open(COOKIE, encoding='utf-8').read().strip()
    if not txt:
        sys.exit('config/cookie.txt 是空的')
    return txt


def missing_queue(conn, mode, limit):
    """缺正文的话题。

    mode=empty ：完全没有 topic_posts 行（1860 个那批）
    mode=all   ：没行 或 行里没有图片链接（含"搜过但没找到"的 fallback 行）
    """
    if mode == 'all':
        cond = ("(p.topic_id IS NULL OR p.pics IS NULL OR p.pics='')")
    else:
        cond = "p.topic_id IS NULL"
    sql = (
        "SELECT t.topic_id, t.word, t.board_id, "
        "       COALESCE(x.onboard_ts, t.first_seen_ts) AS ob "
        "FROM topics t "
        "LEFT JOIN topic_posts p ON p.topic_id = t.topic_id "
        "LEFT JOIN topic_segments x ON x.topic_id = t.topic_id AND x.seg_no = 1 "
        f"WHERE {cond} "
        "ORDER BY t.first_seen_ts DESC "
        "LIMIT ?"
    )
    return conn.execute(sql, (limit,)).fetchall()


def count_missing(conn, mode):
    if mode == 'all':
        cond = "(p.topic_id IS NULL OR p.pics IS NULL OR p.pics='')"
    else:
        cond = "p.topic_id IS NULL"
    return conn.execute(
        "SELECT COUNT(*) FROM topics t "
        "LEFT JOIN topic_posts p ON p.topic_id = t.topic_id "
        f"WHERE {cond}").fetchone()[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=50, help='本次补多少个话题')
    ap.add_argument('--mode', choices=['empty', 'all'], default='empty',
                    help='empty=只补完全没正文的（默认）；all=连"有正文无图"也重抓')
    ap.add_argument('--min-comments', type=int, default=0, help='候选帖最低评论数')
    ap.add_argument('--min-attitudes', type=int, default=0, help='候选帖最低点赞数')
    ap.add_argument('--pages', type=int, default=1, help='搜索翻几页（默认 1，省请求）')
    ap.add_argument('--dry-run', action='store_true', help='只统计不请求')
    ap.add_argument('--verbose', action='store_true')
    args = ap.parse_args()

    conn = sqlite3.connect(DB)
    total_missing = count_missing(conn, args.mode)
    print(f'缺正文话题（mode={args.mode}）：{total_missing} 个')

    if args.dry_run:
        rows = missing_queue(conn, args.mode, args.limit)
        print(f'本次将处理 {len(rows)} 个：')
        for tid, word, bid, ob in rows[:20]:
            print(f'  · {word[:30]}')
        if len(rows) > 20:
            print(f'  … 其余 {len(rows) - 20} 个')
        print('\n（--dry-run，未发任何请求）')
        return 0

    rows = missing_queue(conn, args.mode, args.limit)
    if not rows:
        print('没有需要补的话题，收工。')
        return 0

    cookie = load_cookie()
    f = Fetcher(cookie=cookie, verbose=args.verbose, min_delay=3.5, max_delay=5.5)

    ok = pics = empty = 0
    started = datetime.now()
    for i, (tid, word, bid, ob) in enumerate(rows, 1):
        try:
            cand = discover_search(f, word, 1, pages=args.pages,
                                   min_comments=args.min_comments,
                                   min_attitudes=args.min_attitudes,
                                   prefer_before=ob)
        except LoginWallBlocked as exc:
            print(f'\n⛔ 登录墙，立即停止：{exc}')
            print('   → 需要真登录态 Cookie（_T_WM / MLOGIN），本次已补的已入库。')
            return 2
        except (ThrottleBlocked, Blocked) as exc:
            print(f'\n⛔ 被挡，立即停止：{type(exc).__name__} {exc}')
            print('   → 先停一会儿再跑，别硬冲（会连累定时采样）。')
            return 2

        if not cand:
            conn.execute('INSERT INTO topic_posts(topic_id,board_id,word,'
                         'prefer_fallback,crawled_at) VALUES(?,?,?,1,?)',
                         (tid, bid, word, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
            conn.commit()
            empty += 1
            print(f'[{i}/{len(rows)}] 空  {word[:24]}')
            continue

        mid = cand[0][0]
        try:
            p = fetch_post(f, mid)
        except (ThrottleBlocked, Blocked) as exc:
            print(f'\n⛔ 正文接口被挡，停止：{type(exc).__name__}')
            return 2
        if not p:
            continue

        conn.execute(
            'INSERT OR REPLACE INTO topic_posts(topic_id,board_id,word,mid,text,'
            'screen_name,user_id,created_at,reposts_count,comments_count,'
            'attitudes_count,region_name,source,pics,prefer_fallback,crawled_at) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)',
            (tid, bid, word, p['mid'], p['text'], p['screen_name'], p['user_id'],
             p['created_at'], p['reposts_count'], p['comments_count'],
             p['attitudes_count'], p['region_name'], p['source'], p['pics'],
             datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        conn.commit()
        ok += 1
        has_pic = bool(p.get('pics'))
        pics += 1 if has_pic else 0
        print(f'[{i}/{len(rows)}] {"图" if has_pic else "文"}  {word[:24]}')

    dur = (datetime.now() - started).total_seconds()
    print(f'\n完成：正文 {ok} 条（其中带图 {pics}），空结果 {empty}，'
          f'耗时 {dur / 60:.1f} 分，请求 {f.req_round if hasattr(f, "req_round") else "?"}')
    print('下一步：跑 scripts/fetch_boards_pics.py 下载图片并回填事件表。')
    return 0


if __name__ == '__main__':
    sys.exit(main())

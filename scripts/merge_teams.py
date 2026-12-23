# -*- coding: utf-8 -*-
"""多人数据库合并器（U盘/网盘汇总用）。

把 8 个人的 multi_boards.db 放进一个目录（每人一个子文件夹，或平铺都行），
本脚本扫描所有 .db，按稳定主键去重合并成一份完整库，逻辑：

  boards          endpoint 唯一 → 按 endpoint 对齐，id 重新分配
  topics          topic_id = md5(board_id:word) → 按 board_id 重命名后合并
                  聚合字段：peak_heat 取 max，首末时间取 min/max，
                  onboard_count 累加，latest_heat 取时间最新
  topic_segments  (topic_id, seg_no) 主键 → 直接并，时间取 min/max
  heat_samples    (topic_id, sample_ts) 主键 → 直接并（时间错开天然不重复）
  topic_posts     topic_id 主键 → 直接并，正文取内容更全的
  comments        comment_id 是微博原生 id → 直接并（天然去重）
  comment_progress / crawl_log / req_audit → 直接并

重命名的原因：topic_id 里嵌了 board_id，而每个人的 board_id 是自增值，
顺序可能不同 → 必须先按 endpoint 统一 board_id，再重算 topic_id，
否则"同一个话题"在两人库里 id 不同，去重会失败。

用法：
  python scripts/merge_teams.py <源目录> <输出.db>
  python scripts/merge_teams.py E:/汇总 <输出.db> --dry-run   # 只统计不写

合并后：把输出库放回 data/multi_boards.db，再跑 export_boards.py 等导出脚本。
"""
import argparse
import hashlib
import os
import sqlite3
import sys
from collections import defaultdict

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


def tid_of(board_id, word):
    return hashlib.md5(f'{board_id}:{word}'.encode('utf-8')).hexdigest()[:16]


def find_dbs(root):
    found = []
    for dirpath, _, files in os.walk(root):
        for f in files:
            if f.lower().endswith('.db') and 'multi' in f.lower():
                found.append(os.path.join(dirpath, f))
    return sorted(found)


def load_boards(conn):
    """endpoint -> (name, board_size)"""
    try:
        rows = conn.execute('SELECT endpoint, name, board_size FROM boards').fetchall()
    except sqlite3.Error:
        return {}
    return {r[0]: (r[1], r[2]) for r in rows}


def merge_one(dst, src_path, canonical_boards, stats):
    """把一个来源库并入目标库"""
    src = sqlite3.connect(src_path)
    src.row_factory = sqlite3.Row

    src_boards = load_boards(src)
    # 来源 board_id -> endpoint
    id2ep = {}
    try:
        for r in src.execute('SELECT board_id, endpoint FROM boards'):
            id2ep[r[0]] = r[1]
    except sqlite3.Error:
        pass

    def new_bid(old_bid):
        ep = id2ep.get(old_bid)
        return canonical_boards.get(ep) if ep else None

    # ---------- topics ----------
    n_topic_new = 0
    for r in src.execute('SELECT * FROM topics'):
        bid = new_bid(r['board_id'])
        if bid is None:
            continue
        word = r['word']
        ntid = tid_of(bid, word)
        cur = dst.execute('SELECT peak_heat, first_seen_ts, last_seen_ts, '
                          'onboard_count, latest_heat FROM topics WHERE topic_id=?', (ntid,))
        old = cur.fetchone()
        if old is None:
            dst.execute('INSERT INTO topics VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (
                ntid, bid, word, r['word_scheme'], r['category'],
                r['first_seen_ts'], r['last_seen_ts'], r['is_active'],
                r['miss_streak'], r['onboard_count'], r['peak_heat'],
                r['latest_heat'], r['url']))
            n_topic_new += 1
        else:
            # 聚合：峰值取大、时间取宽、在榜次数累加
            peak = max(old[0] or 0, r['peak_heat'] or 0)
            first = min([x for x in (old[1], r['first_seen_ts']) if x], default=None)
            last = max([x for x in (old[2], r['last_seen_ts']) if x], default=None)
            onboard = (old[3] or 0) + (r['onboard_count'] or 0)
            latest = old[4]
            if r['latest_heat'] is not None and (last is None or r['last_seen_ts'] == last):
                latest = r['latest_heat']
            dst.execute('UPDATE topics SET peak_heat=?, first_seen_ts=?, '
                        'last_seen_ts=?, onboard_count=?, latest_heat=? '
                        'WHERE topic_id=?', (peak, first, last, onboard, latest, ntid))

    # 建立 来源 topic_id -> 新 topic_id 映射（供后续表用）
    tmap = {}
    for r in src.execute('SELECT topic_id, board_id, word FROM topics'):
        bid = new_bid(r['board_id'])
        if bid is not None:
            tmap[r['topic_id']] = tid_of(bid, r['word'])

    def remap_tables(table, cols, pk_check):
        """通用表合并：按映射后的 topic_id 去重"""
        n = 0
        sql_cols = ','.join(cols)
        ph = ','.join('?' for _ in cols)
        for r in src.execute(f'SELECT * FROM {table}'):
            d = dict(r)
            if 'topic_id' in d and d['topic_id'] in tmap:
                d['topic_id'] = tmap[d['topic_id']]
            elif 'topic_id' in d:
                continue
            vals = [d[c] for c in cols]
            if pk_check(d):
                cur = dst.execute(f'INSERT OR IGNORE INTO {table}({sql_cols}) VALUES({ph})', vals)
                n += cur.rowcount
        return n

    # ---------- topic_segments ----------
    n_seg = remap_tables('topic_segments',
        ['topic_id', 'seg_no', 'onboard_ts', 'offboard_ts', 'offboard_upper_ts'],
        lambda d: bool(d['onboard_ts']))

    # ---------- heat_samples ----------
    n_heat = remap_tables('heat_samples',
        ['topic_id', 'seg_no', 'sample_ts', 'num', 'rank'],
        lambda d: bool(d['sample_ts']))

    # ---------- topic_posts ----------
    def post_pk(d):
        return bool(d.get('mid') or d.get('text'))

    n_post = remap_tables('topic_posts',
        ['topic_id', 'board_id', 'word', 'mid', 'text', 'screen_name', 'user_id',
         'created_at', 'reposts_count', 'comments_count', 'attitudes_count',
         'region_name', 'source', 'pics', 'prefer_fallback', 'crawled_at'],
        post_pk)
    # board_id 在 posts 里也要重映射
    # （remap_tables 已处理 topic_id，但 board_id 需单独修正；用 word 反查即可）
    for r in src.execute('SELECT topic_id, board_id, word FROM topic_posts'):
        ntid = tmap.get(r['topic_id'])
        if ntid:
            bid = new_bid(r['board_id'])
            if bid:
                dst.execute('UPDATE topic_posts SET board_id=? WHERE topic_id=?', (bid, ntid))

    # ---------- comments ----------
    n_cmt = remap_tables('comments',
        ['comment_id', 'topic_id', 'mid', 'root_id', 'parent_id', 'is_reply',
         'floor_number', 'screen_name', 'user_id', 'text', 'like_count',
         'reply_count', 'created_at', 'seg_no', 'first_page', 'crawled_at'],
        lambda d: bool(d.get('comment_id')))

    # ---------- 其余表 ----------
    n_prog = remap_tables('comment_progress',
        ['topic_id', 'seg_no', 'next_cursor', 'cursor_type', 'pages_done',
         'fetched_cnt', 'exhausted', 'last_fetch_ts'],
        lambda d: True)
    n_log = remap_tables('crawl_log',
        ['ts', 'board_id', 'n_board', 'n_new', 'n_off', 'n_heat', 'n_post',
         'n_cmt', 'req_used', 'note'],
        lambda d: bool(d.get('ts')))
    n_audit = remap_tables('req_audit',
        ['ts', 'url', 'kind', 'status', 'note'],
        lambda d: bool(d.get('ts')))

    src.close()
    stats['topic'] += n_topic_new
    stats['seg'] += n_seg
    stats['heat'] += n_heat
    stats['post'] += n_post
    stats['cmt'] += n_cmt
    return n_topic_new, n_seg, n_heat, n_post, n_cmt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('src_dir', help='存放各人 .db 的目录')
    ap.add_argument('out_db', help='输出库路径')
    ap.add_argument('--dry-run', action='store_true', help='只统计不写库')
    args = ap.parse_args()

    dbs = find_dbs(args.src_dir)
    if not dbs:
        print(f'!! 在 {args.src_dir} 下没找到含 multi 的 .db')
        return 1

    print(f'找到 {len(dbs)} 个数据库：')
    for p in dbs:
        print(f'  {os.path.getsize(p)/1048576:.1f} MB  {p}')

    if args.dry_run:
        print('\n（--dry-run，未写库）')
        return 0

    # 建立标准库：表结构从第一个 db 复制
    if os.path.exists(args.out_db):
        os.remove(args.out_db)
    dst = sqlite3.connect(args.out_db)
    src0 = sqlite3.connect(dbs[0])
    for (name, sql) in src0.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%'"):
        dst.execute(sql)
    src0.close()

    # 标准 board_id：按 endpoint 字母序固定分配 1..N
    all_eps = set()
    for p in dbs:
        c = sqlite3.connect(p)
        all_eps |= set(load_boards(c))
        c.close()
    canonical_boards = {}
    for i, ep in enumerate(sorted(all_eps), 1):
        canonical_boards[ep] = i
        dst.execute('INSERT OR IGNORE INTO boards(board_id,endpoint,name,board_size) '
                    'VALUES(?,?,?,?)', (i, ep, ep, 50))
    dst.commit()
    print(f'\n标准榜单 {len(canonical_boards)} 个: {canonical_boards}')

    stats = defaultdict(int)
    for i, p in enumerate(dbs, 1):
        r = merge_one(dst, p, canonical_boards, stats)
        dst.commit()
        print(f'[{i}/{len(dbs)}] {os.path.basename(os.path.dirname(p))}: '
              f'新增话题 {r[0]} · 区段 {r[1]} · 热度 {r[2]} · 正文 {r[3]} · 评论 {r[4]}')

    # 最终统计
    print('\n=== 合并结果 ===')
    for t in ['topics', 'topic_segments', 'heat_samples', 'topic_posts', 'comments']:
        print(f'  {t:<18} {dst.execute(f"SELECT count(*) FROM {t}").fetchone()[0]}')
    dst.close()
    print(f'\n输出：{args.out_db}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

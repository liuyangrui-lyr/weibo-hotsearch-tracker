# -*- coding: utf-8 -*-
"""给新话题（尚未进入事件表序号体系的）预下载配图。

临时命名：T{topic_id}-{k}.jpg（T 前缀不会被序号正则误匹配），
等夜间采集结束后重导事件表，再统一按新序号改名。
"""
import os
import sqlite3
import sys
import time

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
from fetch_boards_pics import download, split_pics, to_large  # noqa: E402

IMG = os.path.join(ROOT, 'dataset_boards', '六榜数据集', '事件图')
MAX_PER = 5

# 当前事件表里已有的词（老话题，图已按序号管理）
from openpyxl import load_workbook
wb = load_workbook(os.path.join(ROOT, 'dataset_boards', '六榜数据集', '事件表.xlsx'),
                   read_only=True)
ws = wb.active
hdr = [c.value for c in ws[1]]
i_w = hdr.index('事件名')
known_words = {str(r[i_w]).strip() for r in ws.iter_rows(min_row=2, values_only=True)
               if r[i_w] is not None}
wb.close()

c = sqlite3.connect(os.path.join(ROOT, 'data', 'multi_boards.db'))
rows = c.execute(
    'SELECT topic_id, word, pics FROM topic_posts '
    "WHERE pics IS NOT NULL AND pics != ''").fetchall()
c.close()

todo = []
for tid, word, pics in rows:
    if str(word).strip() in known_words:
        continue                                  # 老话题走序号体系，跳过
    urls = split_pics(pics)[:MAX_PER]
    if urls:
        todo.append((tid, word, urls))

print(f'需下载新话题 {len(todo)} 个，图片候选 '
      f'{sum(len(u) for _, _, u in todo)} 张')

n_ok = n_fail = n_skip = 0
for i, (tid, word, urls) in enumerate(todo, 1):
    for k, u in enumerate(urls, 1):
        dst = os.path.join(IMG, f'T{tid}-{k}.jpg')
        if os.path.exists(dst) and os.path.getsize(dst) > 800:
            n_skip += 1
            continue
        if download(to_large(u), dst):
            n_ok += 1
        else:
            n_fail += 1
            print(f'  ✗ T{tid}-{k} {str(word)[:20]}')
        time.sleep(0.5)
    if i % 50 == 0:
        print(f'  进度 {i}/{len(todo)} · 成功 {n_ok} · 跳过 {n_skip} · 失败 {n_fail}')

print(f'完成：新下载 {n_ok} · 已存在 {n_skip} · 失败 {n_fail}')

# -*- coding: utf-8 -*-
"""把预下载的 T{topic_id}-{k}.jpg 并入正式图库（新序号-{k}.jpg）。

- 用新事件表建立 word -> 新序号 映射（跨榜同名取第一个，与导出脚本口径一致）
- topic_id -> word 查库，word -> 新序号 落地
- 冲突时 k 顺延，绝不覆盖已有文件
- 只做 os.rename，不删除任何文件

用法：python _merge_timgs.py [新事件表.xlsx]
"""
import os
import re
import sqlite3
import sys
from collections import defaultdict

from openpyxl import load_workbook

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMG = os.path.join(ROOT, 'dataset_boards', '六榜数据集', '事件图')
DB = os.path.join(ROOT, 'data', 'multi_boards.db')
TPAT = re.compile(r'^T([^-]+)-(\d+)\.jpg$')
NPAT = re.compile(r'^(\d+)-(\d+)\.jpg$')


def load_word_map(xlsx):
    wb = load_workbook(xlsx, read_only=True)
    ws = wb.active
    hdr = [c.value for c in ws[1]]
    i_no, i_w = hdr.index('序号'), hdr.index('事件名')
    word2no = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        if r[i_no] and r[i_w] is not None:
            word2no.setdefault(str(r[i_w]).strip(), r[i_no])
    wb.close()
    return word2no


def main():
    xlsx = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        ROOT, 'dataset_boards', '六榜数据集', '事件表.xlsx')
    word2no = load_word_map(xlsx)
    print(f'新事件表 {len(word2no)} 个唯一事件名')

    c = sqlite3.connect(DB)
    tid2word = dict(c.execute('select topic_id, word from topics'))
    c.close()

    # 已占用的 (序号, k)
    used = defaultdict(set)
    for f in os.listdir(IMG):
        m = NPAT.match(f)
        if m:
            used[int(m.group(1))].add(int(m.group(2)))

    tf = [f for f in os.listdir(IMG) if TPAT.match(f)]
    placed = nomap = 0
    for f in sorted(tf):
        m = TPAT.match(f)
        tid, k = m.group(1), int(m.group(2))
        word = tid2word.get(tid)
        no = word2no.get(str(word).strip()) if word else None
        if no is None:
            nomap += 1
            continue
        while k in used[no]:
            k += 1
        used[no].add(k)
        os.rename(os.path.join(IMG, f), os.path.join(IMG, f'{no}-{k}.jpg'))
        placed += 1

    print(f'并入 {placed} 张 · 无对应事件 {nomap} 张')
    print(f'现覆盖事件数 {len(used)} 个')


if __name__ == '__main__':
    main()

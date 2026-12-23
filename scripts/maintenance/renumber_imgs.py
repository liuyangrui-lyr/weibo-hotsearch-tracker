# -*- coding: utf-8 -*-
"""重导事件表后，把事件图从「旧序号」改名到「新序号」。

两阶段改名（先全部改成临时名，再落地），避免新旧序号交叉覆盖。
同名冲突时给后者分配新的 k（不删除任何图）。

用法：
  python _renumber_imgs.py 备份_事件表_20261115.xlsx 事件表.xlsx
"""
import os
import re
import sys
from collections import defaultdict

from openpyxl import load_workbook

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMG = os.path.join(ROOT, 'dataset_boards', '六榜数据集', '事件图')
PAT = re.compile(r'^(\d+)-(\d+)\.jpg$')


def load_map(path):
    wb = load_workbook(path, read_only=True)
    ws = wb.active
    hdr = [c.value for c in ws[1]]
    i_no, i_w = hdr.index('序号'), hdr.index('事件名')
    no2word, word2no = {}, {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        if r[i_no] and r[i_w] is not None:
            w = str(r[i_w]).strip()
            no2word[r[i_no]] = w
            word2no.setdefault(w, r[i_no])
    wb.close()
    return no2word, word2no


def main():
    old_path = sys.argv[1] if len(sys.argv) > 1 else 'dataset_boards/六榜数据集/备份_事件表_20261115.xlsx'
    new_path = sys.argv[2] if len(sys.argv) > 2 else 'dataset_boards/六榜数据集/事件表.xlsx'
    old_no2word, _ = load_map(old_path)
    _, new_word2no = load_map(new_path)
    print(f'旧表 {len(old_no2word)} 条 · 新表 {len(new_word2no)} 个唯一事件名')

    files = [f for f in os.listdir(IMG) if PAT.match(f)]
    print(f'待处理 {len(files)} 张')

    # 阶段 1：全部改成临时名
    staged = []                                  # (tmp_name, old_no, k)
    for i, f in enumerate(sorted(files)):
        m = PAT.match(f)
        tmp = f'__ren_{i:06d}.jpg'
        os.rename(os.path.join(IMG, f), os.path.join(IMG, tmp))
        staged.append((tmp, int(m.group(1)), int(m.group(2))))

    # 阶段 2：落地到新序号
    used = defaultdict(set)
    placed = unmapped = 0
    for tmp, old_no, k in staged:
        word = old_no2word.get(old_no)
        new_no = new_word2no.get(word) if word else None
        if new_no is None:
            os.rename(os.path.join(IMG, tmp), os.path.join(IMG, f'{old_no}-{k}.jpg'))
            unmapped += 1
            continue
        while k in used[new_no]:
            k += 1
        used[new_no].add(k)
        os.rename(os.path.join(IMG, tmp), os.path.join(IMG, f'{new_no}-{k}.jpg'))
        placed += 1

    print(f'改名落地 {placed} 张 · 无对应事件保留旧号 {unmapped} 张')
    print(f'现覆盖事件数 {len(used)} 个')


if __name__ == '__main__':
    main()

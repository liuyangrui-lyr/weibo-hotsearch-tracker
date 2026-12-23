# -*- coding: utf-8 -*-
"""把 事件图 目录整理干净：.tmp 转正、重名冲突换号、无效序号隔离。

原则：**不删除任何文件**，冗余/孤立的图挪到 dataset_boards/_图片隔离区/。
可重复运行（幂等）。
"""
import hashlib
import os
import re
import shutil
from collections import defaultdict

from openpyxl import load_workbook

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMG = os.path.join(ROOT, 'dataset_boards', '六榜数据集', '事件图')
QUAR = os.path.join(ROOT, 'dataset_boards', '_图片隔离区')
XLSX = os.path.join(ROOT, 'dataset_boards', '六榜数据集', '事件表.xlsx')

PAT = re.compile(r'^(\d+)-(\d+)\.jpg(\.tmp)?$')


def digest(p):
    h = hashlib.md5()
    with open(p, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    wb = load_workbook(XLSX, read_only=True)
    ws = wb.active
    hdr = [c.value for c in ws[1]]
    i_no = hdr.index('序号')
    valid = {r[i_no] for r in ws.iter_rows(min_row=2, values_only=True) if r[i_no]}
    wb.close()
    print(f'事件表有效序号：{len(valid)} 个')

    os.makedirs(os.path.join(QUAR, 'dup'), exist_ok=True)
    os.makedirs(os.path.join(QUAR, 'orphan'), exist_ok=True)

    files = os.listdir(IMG)
    # 现有正式文件的 序号 → 已用 k 集合，用于冲突时分配新 k
    used = defaultdict(set)
    by_no = defaultdict(list)
    for f in files:
        m = PAT.match(f)
        if m and not m.group(3):
            no, k = int(m.group(1)), int(m.group(2))
            used[no].add(k)
            by_no[no].append(f)

    n_promote = n_reindex = n_dup = n_orphan = n_skip = 0
    for f in sorted(files):
        m = PAT.match(f)
        if not m:
            print(f'  ? 忽略异常文件名：{f}')
            continue
        no, k, is_tmp = int(m.group(1)), int(m.group(2)), bool(m.group(3))
        if no not in valid:
            shutil.move(os.path.join(IMG, f), os.path.join(QUAR, 'orphan', f))
            n_orphan += 1
            continue
        target = f'{no}-{k}.jpg'
        if not is_tmp:
            continue                                    # 已是正式名，不动
        src = os.path.join(IMG, f)
        dst = os.path.join(IMG, target)
        if not os.path.exists(dst):
            os.rename(src, dst)
            used[no].add(k)
            n_promote += 1
            continue
        # 同名冲突：内容相同 → 隔离；内容不同 → 换一个新 k 保留下来
        if os.path.getsize(src) == os.path.getsize(dst) and digest(src) == digest(dst):
            shutil.move(src, os.path.join(QUAR, 'dup', f))
            n_dup += 1
        else:
            new_k = max(used[no] | {0}) + 1
            os.rename(src, os.path.join(IMG, f'{no}-{new_k}.jpg'))
            used[no].add(new_k)
            n_reindex += 1

    have = {int(f.split('-')[0]) for f in os.listdir(IMG) if PAT.match(f)}
    missing = sorted(valid - have)
    print()
    print(f'  .tmp 转正      {n_promote}')
    print(f'  冲突换新号保留  {n_reindex}')
    print(f'  重复内容隔离    {n_dup}')
    print(f'  无效序号隔离    {n_orphan}')
    print(f'  现有正式图 {sum(1 for f in os.listdir(IMG) if PAT.match(f))} 张，'
          f'覆盖 {len(have)} 个事件')
    print(f'  仍无图事件 {len(missing)} 个')
    if missing:
        print('  无图序号样例:', missing[:15])
    print(f'  隔离区：{QUAR}')


if __name__ == '__main__':
    main()

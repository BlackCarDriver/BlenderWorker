#!/usr/bin/env python3
"""Inspect and clean the scratch directory `data/work/`.

Generators write their renders, GLB and bake caches into `data/work/<slug>/`.
That area is disposable: nothing in the workbench reads it, it is not part of a
backup, and it grows without bound because drafts are not reference counted.

    python3 tools/clean_work.py                 # table only, deletes nothing
    python3 tools/clean_work.py --days 7 --yes  # drop entries untouched for 7 days
    python3 tools/clean_work.py --all --yes     # drop every entry
"""
from __future__ import annotations

import argparse
import os
import shutil
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "data" / "work"


def size_of(path: Path) -> int:
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(base) / name).stat().st_size
            except OSError:
                pass
    return total


def human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n:.1f} GB"


def main() -> int:
    ap = argparse.ArgumentParser(description="清理 data/work 草稿目录")
    ap.add_argument("--days", type=int, default=7, help="删除多少天没有改动过的目录（默认 7）")
    ap.add_argument("--all", action="store_true", help="删除全部草稿目录")
    ap.add_argument("--yes", action="store_true", help="真正执行删除；不加只列出")
    args = ap.parse_args()

    if not WORK.is_dir():
        print(f"{WORK.relative_to(ROOT)} 不存在，没有草稿")
        return 0

    now = time.time()
    entries = sorted(p for p in WORK.iterdir() if p.is_dir())
    if not entries:
        print(f"{WORK.relative_to(ROOT)} 是空的")
        return 0

    doomed, total = [], 0
    print(f"{'目录':<28} {'大小':>9}  {'最后改动':<19} 状态")
    for path in entries:
        size = size_of(path)
        total += size
        age_days = (now - path.stat().st_mtime) / 86400
        stale = args.all or age_days >= args.days
        if stale:
            doomed.append(path)
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime))
        print(f"{path.name:<28} {human(size):>9}  {stamp:<19} {'将删除' if stale else '保留'}")

    print(f"\n共 {len(entries)} 个目录 / {human(total)}；本次将删除 {len(doomed)} 个")
    if not args.yes:
        print("这是预览。加 --yes 执行删除。")
        return 0
    if not doomed:
        return 0
    for path in doomed:
        # never step outside data/work, whatever the entry name says
        if WORK not in path.resolve().parents:
            print(f"跳过可疑路径：{path}")
            continue
        shutil.rmtree(path)
        print(f"已删除 {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

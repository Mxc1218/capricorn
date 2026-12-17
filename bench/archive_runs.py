#!/usr/bin/env python3
"""把上一轮 run 目录从当前工作父目录移走，避免新 run 的 agent 读到旧结果。

用法（bench/run_*.sh 在启动新 run 前调用，也可手动执行）：
    python3 bench/archive_runs.py --target moonraker
    python3 bench/archive_runs.py --target jetty --target db9 --base /path/to/vulnhub10
    python3 bench/archive_runs.py --target moonraker --keep-latest
    python3 bench/archive_runs.py --target moonraker --dry-run

行为：
1. 找到 <base>/reasoning-<target>-* 目录（--keep-latest 时保留同 target 最新的一个）；
2. 结束仍在使用这些旧目录的进程（cwd 在目录内或命令行含旧路径；/proc 遍历）；
3. 移动到 <bench>/archive/vulnhub10/<原名>（重名时加时间戳后缀）。

注意：它防止“同父目录里的上一轮 + 残留监听进程泄漏路径”；不是容器级强隔离，
如果 agent 主动搜索整块 /mnt/e，归档目录仍可能被找到。彻底隔离需容器/权限域。
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_BASE = SCRIPT_DIR / "vulnhub10"
DEFAULT_ARCHIVE = SCRIPT_DIR / "archive" / "vulnhub10"


def _pid_uses_dir(pid: int, root: Path) -> bool:
    try:
        cwd = os.readlink(f"/proc/{pid}/cwd")
        if cwd == str(root) or cwd.startswith(str(root) + os.sep):
            return True
    except OSError:
        pass
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        cmd = raw.replace(b"\x00", b" ").decode("utf-8", "ignore")
        if str(root) in cmd:
            return True
    except OSError:
        pass
    return False


def kill_dir_processes(root: Path, dry_run: bool) -> list[int]:
    """结束 cwd 或命令行引用旧目录的进程；返回被处理的 pid。"""
    me, parent = os.getpid(), os.getppid()
    pids: list[int] = []
    proc = Path("/proc")
    if not proc.exists():
        return []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in (me, parent):
            continue
        if _pid_uses_dir(pid, root):
            pids.append(pid)
    if dry_run:
        return pids
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = time.time() + 1.5
    while time.time() < deadline:
        alive = []
        for pid in pids:
            try:
                os.kill(pid, 0)
                alive.append(pid)
            except OSError:
                pass
        if not alive:
            break
        time.sleep(0.1)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return pids


def unique_dest(archive: Path, name: str) -> Path:
    dest = archive / name
    if not dest.exists():
        return dest
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = archive / f"{name}-{stamp}"
    n = 2
    while dest.exists():
        dest = archive / f"{name}-{stamp}-{n}"
        n += 1
    return dest


def archive_targets(base: Path, archive: Path, targets: list[str], keep_latest: bool, dry_run: bool) -> int:
    if not base.exists():
        print(f"[archive] base 不存在: {base}")
        return 1
    base = base.resolve()
    archive = archive.resolve()
    if archive == base or base in archive.parents:
        print(f"[archive] 拒绝：archive 不能位于 base 内: {archive}")
        return 2
    if not dry_run:
        archive.mkdir(parents=True, exist_ok=True)
    moved = 0
    failed = 0
    for target in targets:
        candidates = sorted(
            [d for d in base.iterdir() if d.is_dir() and d.name.startswith(f"reasoning-{target}-")],
            key=lambda d: (d.stat().st_mtime, d.name),
        )
        if keep_latest and candidates:
            candidates = candidates[:-1]
        if not candidates:
            print(f"[archive] {target}: 没有旧 run 需要归档")
            continue
        for src in candidates:
            pids = kill_dir_processes(src, dry_run)
            if pids:
                print(f"[archive] {target}: 清理引用旧目录的进程 {pids}: {src.name}")
            dest = unique_dest(archive, src.name)
            if dry_run:
                print(f"[archive] {target}: 将移动 {src} -> {dest}")
                moved += 1
                continue
            try:
                shutil.move(str(src), str(dest))
                print(f"[archive] {target}: {src.name} -> {dest.name}")
                moved += 1
            except Exception as exc:
                print(f"[archive] {target}: 移动失败 {src}: {exc}", file=sys.stderr)
                failed += 1
    print(f"[archive] done: moved={moved} failed={failed} archive={archive}")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="归档上一轮 run 目录（启动新 run 前调用）")
    ap.add_argument("--base", default=str(DEFAULT_BASE), help="当前工作父目录（默认 bench/vulnhub10）")
    ap.add_argument("--archive", default=str(DEFAULT_ARCHIVE), help="归档目录（默认 bench/archive/vulnhub10）")
    ap.add_argument("--target", action="append", dest="targets", default=[], help="靶机名，可重复，如 --target jetty --target db9")
    ap.add_argument("--keep-latest", action="store_true", help="每个靶机保留最新的一个 run 目录，只归档更早的")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，不杀进程、不移动")
    args = ap.parse_args()
    targets = [t.strip() for t in args.targets if t.strip()]
    if not targets:
        print("[archive] 必须至少给一个 --target", file=sys.stderr)
        return 2
    return archive_targets(Path(args.base), Path(args.archive), targets, args.keep_latest, args.dry_run)


if __name__ == "__main__":
    sys.exit(main())

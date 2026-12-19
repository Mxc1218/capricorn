"""唯一的观测入口。真实模式无写接口，不执行模型提供的命令。"""
from datetime import datetime, timezone
from pathlib import Path
import json
import hashlib


def fingerprint(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda:f.read(65536),b""):
            h.update(block)
    return h.hexdigest()


class Sim:
    mode="仿真"
    experiment=True

    def __init__(self,spec,truth):
        self.__config=truth
        self.__nodes=spec["nodes"]
        roots={n["id"] for n in self.__nodes if not n.get("parents")}
        if not set(truth["roots"])<=roots:
            raise ValueError("仿真使用了未知根节点")

    def read(self,key,attempt,blocked=()):
        # 环境按事件向下传播异常。诊断器无法通过 read 获取其他节点的状态。
        cfg=self.__config
        active=set(cfg["roots"])-set(blocked)
        while True:
            prev=len(active)
            for n in self.__nodes:
                p=n.get("parents",[])
                if p and n["id"] not in blocked:
                    if (all if n.get("gate")=="all" else any)(x in active for x in p):
                        active.add(n["id"])
            if len(active)==prev:
                break
        sample=f"{key}:{attempt}"
        value=key in active
        if not blocked:
            if sample in cfg.get("flip",[]):
                value=not value
            if sample in cfg.get("lost",[]):
                value=None
        label=next(n["label"] for n in self.__nodes if n["id"]==key)
        state="无读数" if value is None else ("异常" if value else "正常")
        return dict(value=value,source=f"{key}/通道{attempt}",instant="隔离对照" if blocked else "事发窗口",
                    raw=f"{label} · {state}（仿真）")


class Replay:
    mode="日志复盘"
    experiment=False

    def __init__(self, db, path, keys):
        self.db=db
        self.db.execute("CREATE TABLE IF NOT EXISTS samples (k TEXT,s TEXT,p TEXT,PRIMARY KEY(k,s))")
        if not db.execute("SELECT 1 FROM samples LIMIT 1").fetchone():
            windows=set()
            with db, Path(path).open(encoding="utf-8-sig") as src:
                for line in src:
                    if not line.strip():
                        continue
                    row=json.loads(line)
                    windows.add(row.get("window","default"))
                    if len(windows)>1:
                        raise ValueError("检测到多个时间窗口，请使用 windows.py")
                    if row["key"] not in keys or not row["source"] or not row["instant"] or not isinstance(row["raw"],str):
                        raise ValueError("日志字段或指标不合法")
                    if row["value"] is not None and type(row["value"]) is not bool:
                        raise ValueError("value 应为 true、false 或 null")
                    db.execute("INSERT OR IGNORE INTO samples VALUES (?,?,?)",(row["key"],row["source"],line))

    def read(self,key,attempt,blocked=()):
        if blocked:
            raise ValueError("历史记录不可干预")
        item=self.db.execute("SELECT p FROM samples WHERE k=? ORDER BY rowid LIMIT 1 OFFSET ?",(key,attempt-1)).fetchone()
        if not item:
            return dict(value=None,source="缺失",instant="记录窗口",raw="没有更多独立来源")
        r=json.loads(item[0])
        return {k:r[k] for k in ("value","instant","source","raw")}


class Local:
    mode="本机只读"
    experiment=False

    def read(self,key,attempt,blocked=()):
        if blocked:
            raise ValueError("真实机器禁止干预")
        import psutil
        import os
        if key=="cpu":
            v=psutil.cpu_percent(interval=.5)
        elif key=="ram":
            v=psutil.virtual_memory().percent
        elif key=="disk":
            v=psutil.disk_usage(os.environ.get("SystemDrive","")+"/").percent
        else:
            raise ValueError("不支持的本机指标")
        threshold=95 if key=="disk" else 90
        return dict(value=v>=threshold,source=f"本机采样{attempt}",instant=datetime.now(timezone.utc).isoformat(),
                    raw=f"{key} 使用率 {v:.1f}%，本次示例阈值 {threshold}%")

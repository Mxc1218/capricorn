"""共享资产图 —— 系统基础收集与 agent 持续补充的资产摘要。

和事实/猜想分开：
- 事实是原始证据；
- 猜想是待验证方向；
- 资产图是去重后的“目标上有什么”（主机、服务、URL、身份、凭据等），每个资产用 refs 指向依据事实。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path


def _one_line(text, width: int = 180) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= width else s[:width] + "…"


class AssetStore:
    """append-only 的资产事件文件 assets.jsonl；读取时折叠成最新节点/边。"""

    def __init__(self, workdir):
        self.workdir = Path(workdir)
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.path = self.workdir / "assets.jsonl"
        self._lock = threading.RLock()

    # -- 低层读写 -------------------------------------------------------------
    def _events(self):
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if isinstance(ev, dict):
                out.append(ev)
        return out

    def _append(self, ev):
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")

    def _fold(self):
        nodes, edges = {}, {}
        for ev in self._events():
            if ev.get("op") == "node" and ev.get("id"):
                nid = str(ev["id"])
                old = nodes.get(nid, {})
                old.update({k: v for k, v in ev.items() if k != "op"})
                nodes[nid] = old
            elif ev.get("op") == "edge" and ev.get("id"):
                eid = str(ev["id"])
                old = edges.get(eid, {})
                old.update({k: v for k, v in ev.items() if k != "op"})
                edges[eid] = old
        return nodes, edges

    # -- 读 -------------------------------------------------------------------
    def all_nodes(self):
        return sorted(self._fold()[0].values(), key=lambda n: str(n.get("id") or ""))

    def all_edges(self):
        return sorted(self._fold()[1].values(), key=lambda e: str(e.get("id") or ""))

    def stats(self):
        nodes = self.all_nodes()
        edges = self.all_edges()
        by_kind = {}
        for n in nodes:
            k = str(n.get("kind") or "other")
            by_kind[k] = by_kind.get(k, 0) + 1
        return {"nodes": len(nodes), "edges": len(edges), "by_kind": by_kind}

    def snapshot_text(self, max_nodes: int = 50, max_edges: int = 50) -> str:
        nodes = self.all_nodes()
        edges = self.all_edges()
        if not nodes:
            return "（资产图空）"
        lines = ["## 资产节点（共 %d 个）" % len(nodes)]
        for n in nodes[:max_nodes]:
            extra = ""
            if n.get("details"):
                extra += " | " + _one_line(n.get("details"), 160)
            if n.get("refs"):
                extra += " | refs=" + ",".join(str(x) for x in n.get("refs") or [])
            lines.append("- %s [%s] %s%s" % (n.get("id"), n.get("kind"), _one_line(n.get("name"), 90), extra))
        if len(nodes) > max_nodes:
            lines.append("- ... 还有 %d 个资产，用 asset_read 查看完整列表" % (len(nodes) - max_nodes))
        if edges:
            lines.append("## 资产关系（共 %d 条）" % len(edges))
            for e in edges[:max_edges]:
                lines.append("- %s --%s--> %s" % (e.get("from"), e.get("rel"), e.get("to")))
            if len(edges) > max_edges:
                lines.append("- ... 还有 %d 条关系" % (len(edges) - max_edges))
        return "\n".join(lines)

    # -- 写 -------------------------------------------------------------------
    def add(self, kind: str, name: str, details: str = "", refs=None,
            source: str = "agent", key: str = ""):
        """新增或合并同类资产（key/kind+name 去重）；返回最新节点。"""
        kind = str(kind or "other").strip() or "other"
        name = str(name or "").strip()
        if not name:
            raise ValueError("资产 name 不能为空")
        if isinstance(refs, str):
            refs = [x.strip() for x in refs.split(",") if x.strip()]
        else:
            refs = [str(x).strip() for x in (refs or []) if str(x).strip()]
        key = str(key or ("%s|%s" % (kind.lower(), name.lower())))
        with self._lock:
            nodes, _ = self._fold()
            existing = None
            for n in nodes.values():
                if str(n.get("key") or "") == key:
                    existing = n
                    break
            now = time.time()
            if existing:
                old_refs = list(existing.get("refs") or [])
                merged_refs = list(dict.fromkeys(old_refs + refs))
                old_details = str(existing.get("details") or "")
                if details and _one_line(details, 100000) not in old_details:
                    old_details = (old_details + "\n" + details).strip() if old_details else str(details)
                node = dict(existing)
                node.update({"details": old_details, "refs": merged_refs,
                             "updated": now, "source": existing.get("source") or source})
            else:
                node = {"id": "a%03d" % (len(nodes) + 1), "kind": kind, "name": name,
                        "key": key, "details": str(details or ""), "refs": refs,
                        "source": source, "created": now, "updated": now}
            self._append({"op": "node", **node})
            return node

    def link(self, from_id: str, to_id: str, rel: str, refs=None,
             source: str = "agent"):
        """在两个资产之间加关系（from --rel--> to），重复关系去重。"""
        from_id = str(from_id or "").strip()
        to_id = str(to_id or "").strip()
        rel = str(rel or "related").strip()
        refs = [str(x).strip() for x in (refs or []) if str(x).strip()]
        with self._lock:
            nodes, edges = self._fold()
            if from_id not in nodes:
                return {"ok": False, "error": "from 资产不存在: %s" % from_id}
            if to_id not in nodes:
                return {"ok": False, "error": "to 资产不存在: %s" % to_id}
            for e in edges.values():
                if str(e.get("from")) == from_id and str(e.get("to")) == to_id and str(e.get("rel")) == rel:
                    old_refs = list(e.get("refs") or [])
                    merged = list(dict.fromkeys(old_refs + refs))
                    if merged != old_refs:
                        e = dict(e)
                        e["refs"] = merged
                        e["updated"] = time.time()
                        self._append({"op": "edge", **e})
                    return {"ok": True, "id": e.get("id"), "existing": True}
            now = time.time()
            edge = {"id": "ae%03d" % (len(edges) + 1), "from": from_id, "to": to_id,
                    "rel": rel, "refs": refs, "source": source,
                    "created": now, "updated": now}
            self._append({"op": "edge", **edge})
            return {"ok": True, "id": edge["id"], "existing": False}

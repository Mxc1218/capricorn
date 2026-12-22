"""Human-uploaded asset graph, kept separate from agent assets.

Storage: workdir/human_assets.json
Accepted input:
  {"nodes":[{"id","kind","name","details","refs"}], "edges":[{"id","from","to","rel"}]}
  {"entities":[{"id","type","name"}], "relations":[{"id","source","target","predicate"}]}
  JSONL node/edge events are also accepted.
"""
from __future__ import annotations

import json
import time
from pathlib import Path


def _list(value):
    return value if isinstance(value, list) else []


def parse_upload(text: str):
    """Parse JSON or JSONL upload text -> (raw_dict, error)."""
    text = str(text or "").strip()
    if not text:
        return None, "上传内容为空"
    try:
        obj = json.loads(text)
        if isinstance(obj, list):
            return {"nodes": obj}, None
        if not isinstance(obj, dict):
            return None, "JSON 顶层必须是对象或数组"
        return obj, None
    except Exception:
        pass
    rows = []
    try:
        for line in text.splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    except Exception as exc:
        return None, "不是合法 JSON/JSONL: " + str(exc)
    nodes, edges = [], []
    for row in rows:
        if not isinstance(row, dict):
            continue
        op = str(row.get("op") or "").lower()
        if op == "edge" or ("from" in row and "to" in row) or ("source" in row and "target" in row):
            edges.append(row)
        else:
            nodes.append(row)
    return {"nodes": nodes, "edges": edges}, None


def normalize_graph(raw: dict, filename: str = "") -> dict:
    nodes_in = _list(raw.get("nodes")) + _list(raw.get("assets")) + _list(raw.get("entities"))
    edges_in = _list(raw.get("edges")) + _list(raw.get("relations"))
    nodes, edges = [], []
    ids = set()
    for i, n in enumerate(nodes_in):
        if isinstance(n, str):
            n = {"name": n}
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id") or ("hn%03d" % (i + 1)))
        if nid in ids:
            nid = "%s_%d" % (nid, i + 1)
        ids.add(nid)
        kind = str(n.get("kind") or n.get("type") or n.get("class") or "other")
        name = str(n.get("name") or n.get("title") or n.get("label") or nid)
        details = str(n.get("details") or n.get("description") or n.get("summary") or "")
        refs = n.get("refs") or n.get("references") or []
        if isinstance(refs, str):
            refs = [x.strip() for x in refs.split(",") if x.strip()]
        nodes.append({
            "id": nid, "kind": kind, "name": name, "details": details,
            "refs": [str(x) for x in refs],
            "source": "human", "raw": n,
        })
    for i, e in enumerate(edges_in):
        if not isinstance(e, dict):
            continue
        a = e.get("from") or e.get("source") or e.get("s")
        b = e.get("to") or e.get("target") or e.get("t")
        if not a or not b:
            continue
        rel = e.get("rel") or e.get("relation") or e.get("predicate") or e.get("type") or "related_to"
        edges.append({
            "id": str(e.get("id") or ("he%03d" % (i + 1))),
            "from": str(a), "to": str(b), "rel": str(rel),
            "source": "human", "raw": e,
        })
    return {"version": 1, "uploaded_at": time.time(), "filename": str(filename or ""),
            "nodes": nodes, "edges": edges}


def save_upload(workdir, raw: dict, filename: str = "") -> dict:
    data = normalize_graph(raw, filename=filename)
    work = Path(workdir)
    work.mkdir(parents=True, exist_ok=True)
    (work / "human_assets.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def load_upload(workdir) -> dict:
    p = Path(workdir) / "human_assets.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"version": 1, "uploaded_at": 0, "filename": "", "nodes": [], "edges": []}
    if not isinstance(data, dict):
        return {"version": 1, "uploaded_at": 0, "filename": "", "nodes": [], "edges": []}
    data.setdefault("nodes", [])
    data.setdefault("edges", [])
    data.setdefault("filename", "")
    data.setdefault("uploaded_at", 0)
    return data


def clear_upload(workdir):
    p = Path(workdir) / "human_assets.json"
    try:
        p.unlink()
    except FileNotFoundError:
        pass

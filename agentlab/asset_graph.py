#!/usr/bin/env python3
"""Minimal asset graph for the 3-agent preview.

Agents emit structured claims; this module owns canonical IDs, dedupe,
evidence checks and the current graph view. Nothing here is a preloaded
fact graph: all content must arrive through asset_commit.
"""
from __future__ import annotations
import json, pathlib, time, re

# --- relation vocabulary -------------------------------------------------
# Core predicates carry an expected direction (subject type -> object type).
# Aliases are folded into a canonical predicate (optionally flipping the
# direction). Unknown predicates are namespaced as ext.<slug> so agents can
# extend the graph without inventing ambiguous verbs.
ENTITY_TYPE_ALIASES = {
    "webapp": "web_application", "web_app": "web_application",
    "application": "web_application", "website": "web_application",
    "endpoint": "web_endpoint", "url": "web_endpoint", "page": "web_endpoint",
    "port": "service", "daemon": "service",
    "device": "host", "machine": "host", "server": "host",
}

# alias -> (canonical predicate, invert direction)
PREDICATE_ALIASES = {
    "running_on": ("runs_on", False),
    "installed_on": ("runs_on", False),
    "deployed_on": ("runs_on", False),
    "hosts": ("runs_on", True),          # host hosts service == service runs_on host
    "hosted_by": ("hosted_on", False),
    "listening_on": ("listens_on", False),
    "serve": ("serves", False),
    "served_by": ("serves", True),       # X served_by Y == Y serves X
    "expose": ("exposes", False),
    "exposed_by": ("exposes", True),
    "belongs_to": ("part_of", False),
    "includes": ("contains", False),
    "mounted_to": ("mounted_on", False),
    "uses": ("uses", False),
    "writes": ("writes", False),
    "authenticates_with": ("authenticates_with", False),
    "connects_to": ("connects_to", False),
    "resolves_to": ("resolves_to", False),
    "related_to": ("related_to", False),
}

# predicate -> (allowed subject types, allowed object types); None = unchecked
PREDICATE_SPECS = {
    "runs_on": ({"service", "web_application", "web_endpoint", "process"}, {"host"}),
    "listens_on": ({"service", "process"}, {"host"}),
    "hosted_on": ({"web_application", "web_endpoint", "service"}, {"host", "service"}),
    "serves": ({"service", "web_application"}, {"web_application", "web_endpoint"}),
    "contains": (None, None),
    "part_of": (None, None),
    "mounted_on": ({"web_endpoint", "file", "directory"}, {"host", "service"}),
    "uses": (None, None),
    "writes": ({"host", "service", "web_application", "process"}, {"file", "web_endpoint", "directory"}),
    "authenticates_with": ({"host", "service", "web_application", "user"}, {"credential"}),
    "exposes": ({"host", "web_application", "service"}, {"service", "web_endpoint"}),
    "connects_to": (None, None),
    "resolves_to": ({"hostname", "domain"}, {"host"}),
    "related_to": (None, None),
}

# relation predicate -> which endpoint is the parent in the containment tree
TREE_PARENT = {
    "runs_on": "target", "listens_on": "target", "hosted_on": "target",
    "mounted_on": "target", "part_of": "target", "contains": "source",
}

def _slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")

def normalize_type(etype):
    s = _slug(etype)
    return ENTITY_TYPE_ALIASES.get(s, s)

def normalize_predicate(pred):
    """Return (canonical_predicate, inverted). Unknown verbs become ext.<slug>."""
    raw = str(pred or "").strip().lower()
    s = _slug(raw)
    if not s:
        return "", False
    if raw.startswith(("ext.", "ext:", "ext_")) or raw.startswith("x."):
        rest = s
        for prefix in ("ext_", "x_"):
            if rest.startswith(prefix):
                rest = rest[len(prefix):]
                break
        return ("ext." + rest, False) if rest else ("ext.unknown", False)
    if s in PREDICATE_ALIASES:
        return PREDICATE_ALIASES[s]
    if s in PREDICATE_SPECS:
        return s, False
    return "ext." + s, False

def normalize_relation_direction(predicate, source_type, target_type):
    """True when the edge must be reversed to match the predicate's core direction."""
    spec = PREDICATE_SPECS.get(predicate)
    if not spec:
        return False
    allowed_subject, allowed_object = spec
    if allowed_subject is None or allowed_object is None:
        return False
    src = normalize_type(source_type)
    tgt = normalize_type(target_type)
    forward = src in allowed_subject and tgt in allowed_object
    reverse = src in allowed_object and tgt in allowed_subject
    return (not forward) and reverse

class EvidenceStore:
    def __init__(self, path):
        self.path = pathlib.Path(path); self.path.parent.mkdir(parents=True, exist_ok=True)
        self.n = 0; self.rows = []
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try: r = json.loads(line)
                except Exception: continue
                self.rows.append(r); self.n = max(self.n, int(str(r.get("id","obs_0000")).split("_")[-1]))
    def add(self, agent, turn, tool, args, output):
        self.n += 1
        row = {"id": "obs_%04d" % self.n, "agent": agent, "turn": turn,
               "tool": tool, "args": args, "output": str(output)[:50000], "ts": time.time()}
        self.rows.append(row)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row["id"]
    def has(self, oid):
        return any(r.get("id") == oid for r in self.rows)

class AssetGraph:
    def __init__(self, workdir):
        self.workdir = pathlib.Path(workdir); self.workdir.mkdir(parents=True, exist_ok=True)
        self.claims_path = self.workdir / "asset_claims.jsonl"
        self.graph_path = self.workdir / "asset_graph.json"
        self.claims = []; self.entities = {}; self.relations = []; self.properties = []
        self.n_entity = 0; self.n_claim = 0
        if self.claims_path.exists():
            for line in self.claims_path.read_text(encoding="utf-8").splitlines():
                try: c = json.loads(line)
                except Exception: continue
                self.claims.append(c)
                self.n_claim = max(self.n_claim, int(str(c.get("id","c_0000")).split("_")[-1]))
        if self.graph_path.exists():
            try:
                g = json.loads(self.graph_path.read_text(encoding="utf-8"))
                self.entities = {e["id"]: e for e in g.get("entities", [])}
                self.relations = g.get("relations", [])
                self.properties = g.get("properties", [])
                self.n_entity = max([int(str(i).split("_")[-1]) for i in self.entities] or [0])
                if self._normalize_loaded():
                    self._save()
            except Exception:
                pass
    def _normalize_loaded(self):
        """Repair legacy graphs in place: entity types, predicate aliases,
        edge direction and duplicate relations. Returns True when changed."""
        changed = False
        for e in self.entities.values():
            nt = normalize_type(e.get("type", ""))
            if nt != e.get("type"):
                e["type"] = nt; changed = True
        seen = set(); kept = []
        for rel in self.relations:
            src = rel.get("source"); tgt = rel.get("target")
            if src not in self.entities or tgt not in self.entities:
                changed = True; continue
            raw_pred = rel.get("predicate", "")
            pred, inverted = normalize_predicate(raw_pred)
            if inverted:
                src, tgt = tgt, src
            if normalize_relation_direction(pred, self.entities[src].get("type", ""),
                                            self.entities[tgt].get("type", "")):
                src, tgt = tgt, src
            key = (src, pred, tgt)
            if key in seen:
                changed = True; continue
            seen.add(key)
            if (src, pred, tgt) != (rel.get("source"), raw_pred, rel.get("target")):
                changed = True
                flipped = (src, tgt) != (rel.get("source"), rel.get("target"))
                rel["source"], rel["target"], rel["predicate"] = src, tgt, pred
                if raw_pred and raw_pred != pred:
                    rel.setdefault("raw_predicate", raw_pred)
                if flipped:
                    rel["direction_normalized"] = True
            kept.append(rel)
        if len(kept) != len(self.relations):
            changed = True
        self.relations = kept
        return changed
    def _claim(self, kind, subject, predicate, obj, evidence_refs, agent, **extra):
        self.n_claim += 1
        c = {"id": "c_%04d" % self.n_claim, "kind": kind, "subject": subject,
             "predicate": predicate, "object": obj, "evidence_refs": evidence_refs,
             "agent": agent, "ts": time.time()}
        c.update(extra)
        self.claims.append(c)
        with self.claims_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
        return c
    def _find(self, ref, refs, name="", etype="", identifiers=None):
        if ref and ref in self.entities: return ref
        if ref and ref in refs: return refs[ref]
        ids = set(str(x) for x in (identifiers or []))
        for e in self.entities.values():
            if ids and ids & set(e.get("identifiers", [])): return e["id"]
            if name and e.get("name", "").lower() == name.lower() and (not etype or e.get("type") == etype):
                return e["id"]
        return None
    def commit(self, agent, args, evidence):
        refs = [str(x) for x in (args.get("observation_refs") or [])]
        if args.get("no_change"):
            for r in refs:
                if not evidence.has(r): return {"ok": False, "error": "unknown observation_ref: " + r}
            self._claim("no_change", "", "", args.get("reason", ""), refs, agent)
            return {"ok": True, "no_change": True, "claim_count": len(self.claims), "entity_map": {}}
        if not refs:
            return {"ok": False, "error": "asset_commit requires observation_refs (or no_change=true)"}
        for r in refs:
            if not evidence.has(r): return {"ok": False, "error": "unknown observation_ref: " + r}
        refs_map = {}
        errors = []
        # phase 1: entities (local ref -> canonical id)
        for e in args.get("entities") or []:
            local = str(e.get("ref") or e.get("local_ref") or "").strip()
            name = str(e.get("name") or "").strip()
            etype = normalize_type(e.get("type") or "")
            if not name or not etype:
                errors.append("entity requires name and type"); continue
            existing = self._find(str(e.get("id") or ""), refs_map, name, etype, e.get("identifiers"))
            if existing:
                ent = self.entities[existing]
                ent.setdefault("identifiers", [])
                for i in e.get("identifiers") or []:
                    if i not in ent["identifiers"]: ent["identifiers"].append(i)
                if not ent.get("description") and e.get("description"): ent["description"] = e["description"]
                cid = existing
            else:
                self.n_entity += 1; cid = "asset_%04d" % self.n_entity
                ent = {"id": cid, "name": name, "type": etype,
                       "identifiers": list(e.get("identifiers") or []),
                       "description": e.get("description", ""), "properties": {}, "created_at": time.time()}
                self.entities[cid] = ent
                self._claim("entity", cid, "type", etype, refs, agent, name=name,
                            identifiers=ent["identifiers"], description=ent["description"])
            if local: refs_map[local] = cid
            self._claim("entity_assert", cid, "name", name, refs, agent)
        # phase 2: properties
        for p in args.get("properties") or []:
            sref = str(p.get("subject") or p.get("entity") or "")
            sid = self._find(sref, refs_map)
            pred = str(p.get("predicate") or p.get("property") or "").strip()
            val = p.get("value")
            if val is None: val = p.get("object")
            if not sid or not pred: errors.append("property needs known subject and predicate"); continue
            val = str(val)
            self.properties.append({"id": "p_%04d" % (len(self.properties)+1), "subject": sid,
                                    "predicate": pred, "value": val, "evidence_refs": refs, "agent": agent})
            self.entities[sid].setdefault("properties", {})[pred] = val
            self._claim("property", sid, pred, val, refs, agent)
        # phase 3: relations (alias-normalized, direction-checked, deduped)
        normalizations = []
        for r in args.get("relations") or []:
            sref = str(r.get("source") or r.get("from") or "")
            tref = str(r.get("target") or r.get("to") or "")
            sid = self._find(sref, refs_map); tid = self._find(tref, refs_map)
            raw_pred = str(r.get("predicate") or r.get("relation") or "").strip()
            if not sid or not tid or not raw_pred:
                errors.append("relation needs known source/target and predicate"); continue
            pred, inverted = normalize_predicate(raw_pred)
            swapped = False
            if inverted:
                sid, tid = tid, sid; swapped = True
            if normalize_relation_direction(pred, self.entities[sid].get("type", ""),
                                            self.entities[tid].get("type", "")):
                sid, tid = tid, sid; swapped = True
            note = {"from": raw_pred, "to": pred, "swapped": swapped,
                    "source": sid, "target": tid}
            existing = next((e for e in self.relations
                             if e["source"] == sid and e["predicate"] == pred
                             and e["target"] == tid), None)
            if existing:
                note["duplicate"] = True; note["id"] = existing["id"]
                normalizations.append(note)
                self._claim("relation", sid, pred, tid, refs, agent,
                            relation_id=existing["id"], duplicate=True,
                            description=r.get("description", ""))
                continue
            rid = "r_%04d" % (len(self.relations)+1)
            edge = {"id": rid, "source": sid, "target": tid, "predicate": pred,
                    "description": r.get("description", ""), "evidence_refs": refs, "agent": agent}
            if raw_pred != pred:
                edge["raw_predicate"] = raw_pred
            if swapped:
                edge["direction_normalized"] = True
            self.relations.append(edge)
            note["id"] = rid
            normalizations.append(note)
            self._claim("relation", sid, pred, tid, refs, agent, relation_id=rid,
                        description=edge["description"], raw_predicate=raw_pred,
                        direction_normalized=swapped)
        self._save()
        return {"ok": not bool(errors), "errors": errors, "entity_map": refs_map,
                "entities": len(self.entities), "relations": len(self.relations),
                "properties": len(self.properties), "claims": len(self.claims),
                "normalizations": normalizations}
    def _save(self):
        g = {"entities": [{"id": e["id"], "name": e["name"], "type": e["type"],
                           "identifiers": e.get("identifiers", []), "description": e.get("description", ""),
                           "properties": e.get("properties", {})} for e in self.entities.values()],
             "relations": self.relations, "properties": self.properties,
             "claims": self.claims}
        self.graph_path.write_text(json.dumps(g, ensure_ascii=False, indent=2), encoding="utf-8")
        return g
    def tree(self):
        """Derived containment tree only; canonical storage is still the graph."""
        children = {eid: [] for eid in self.entities}
        has_parent = set()
        for r in self.relations:
            side = TREE_PARENT.get(r["predicate"])
            if not side: continue
            if side == "target":
                child, parent = r["source"], r["target"]
            else:
                child, parent = r["target"], r["source"]
            if child not in self.entities or parent not in self.entities: continue
            if child == parent: continue
            children.setdefault(parent, []).append(child)
            has_parent.add(child)
        def node(eid, seen):
            if eid in seen: return None
            e = self.entities.get(eid, {})
            kids = []
            for c in children.get(eid, []):
                sub = node(c, seen | {eid})
                if sub: kids.append(sub)
            return {"id": eid, "name": e.get("name", eid), "type": e.get("type", ""),
                    "properties": e.get("properties", {}), "children": kids}
        roots = [eid for eid in self.entities if eid not in has_parent]
        return [node(r, set()) for r in roots]
    def snapshot(self):
        return {"entities": [{"id": e["id"], "name": e["name"], "type": e["type"],
                              "identifiers": e.get("identifiers", []), "description": e.get("description", ""),
                              "properties": e.get("properties", {})} for e in self.entities.values()],
                "relations": self.relations, "properties": self.properties,
                "claims": self.claims, "tree": self.tree()}

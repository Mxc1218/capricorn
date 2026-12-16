"""Typed target graph for the agent.

This module is intentionally dependency-free. It is the first step away from a
flat text board: facts become entities with stable identities, relations,
status, confidence, and provenance.
"""
from __future__ import annotations

import json
import pathlib
import re
import time
from dataclasses import dataclass, field
from typing import Any


NODE_TYPES = {
    "Host", "Service", "Endpoint", "Feature", "Actor", "Input", "Consumer",
    "Credential", "Access", "Artifact", "Hypothesis", "Evidence", "Note",
}
EDGE_TYPES = {
    "hosts", "exposes", "implements", "accepts", "processed_by", "stored_at",
    "consumed_by", "observed_at", "grants", "on", "about", "expects",
    "supported_by", "contradicted_by", "derived_from", "related_to",
}
STATUS_RANK = {"unknown": 0, "hypothesis": 1, "inferred": 1, "observed": 2, "confirmed": 3, "rejected": 4}


def _now() -> float:
    return time.time()


def _slug(value: str, limit: int = 80) -> str:
    value = re.sub(r"[^a-zA-Z0-9._:/-]+", "-", str(value or "")).strip("-")
    return value[:limit] or "unknown"


def host_id(ip: str) -> str:
    return "host:" + str(ip)


def service_id(ip: str, port: int, proto: str = "tcp") -> str:
    return "service:%s:%s/%s" % (ip, port, proto)


def endpoint_id(method: str, path: str) -> str:
    return "endpoint:%s:%s" % (str(method or "GET").upper(), str(path or "/"))


def feature_id(url: str) -> str:
    return "feature:" + _slug(url)


def evidence_id(fact_id: str) -> str:
    return "evidence:" + _slug(fact_id)


@dataclass
class Node:
    id: str
    type: str
    props: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    status: str = "observed"
    evidence: list[str] = field(default_factory=list)
    source: str = ""
    first_seen: float = field(default_factory=_now)
    last_seen: float = field(default_factory=_now)

    def __post_init__(self) -> None:
        if self.type not in NODE_TYPES:
            raise ValueError("unknown node type: %s" % self.type)
        if self.status not in STATUS_RANK:
            raise ValueError("unknown status: %s" % self.status)
        self.confidence = max(0.0, min(1.0, float(self.confidence)))

    def merge(self, other: "Node") -> None:
        self.props.update({k: v for k, v in other.props.items() if v is not None})
        self.confidence = max(self.confidence, other.confidence)
        if STATUS_RANK[other.status] > STATUS_RANK[self.status]:
            self.status = other.status
        for item in other.evidence:
            if item not in self.evidence:
                self.evidence.append(item)
        self.last_seen = max(self.last_seen, other.last_seen)
        if other.source:
            self.source = other.source

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "props": self.props,
            "confidence": self.confidence,
            "status": self.status,
            "evidence": self.evidence,
            "source": self.source,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Node":
        return cls(**data)


@dataclass
class Edge:
    source: str
    target: str
    type: str
    props: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    status: str = "observed"
    evidence: list[str] = field(default_factory=list)
    first_seen: float = field(default_factory=_now)
    last_seen: float = field(default_factory=_now)

    def __post_init__(self) -> None:
        if self.type not in EDGE_TYPES:
            raise ValueError("unknown edge type: %s" % self.type)
        if self.status not in STATUS_RANK:
            raise ValueError("unknown status: %s" % self.status)
        self.confidence = max(0.0, min(1.0, float(self.confidence)))

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.type, self.source, self.target)

    def merge(self, other: "Edge") -> None:
        self.props.update({k: v for k, v in other.props.items() if v is not None})
        self.confidence = max(self.confidence, other.confidence)
        if STATUS_RANK[other.status] > STATUS_RANK[self.status]:
            self.status = other.status
        for item in other.evidence:
            if item not in self.evidence:
                self.evidence.append(item)
        self.last_seen = max(self.last_seen, other.last_seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "target": self.target,
            "type": self.type,
            "props": self.props,
            "confidence": self.confidence,
            "status": self.status,
            "evidence": self.evidence,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Edge":
        return cls(**data)


@dataclass
class FeatureCard:
    """Minimum semantic contract for a page or business feature.

    downstream_consumers may contain an explicit unknown consumer, but the
    key must exist. A feature without purpose/consumer is a discovery task,
    not an exploitation target.
    """

    url: str
    purpose: str
    actors: list[str]
    inputs: list[str]
    processing: str
    downstream_consumers: list[dict[str, Any]]
    observable_effects: list[dict[str, Any]] = field(default_factory=list)
    storage: str = ""
    confidence: float = 0.5
    status: str = "inferred"
    evidence: list[str] = field(default_factory=list)
    id: str = ""

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.url:
            errors.append("url is required")
        if not self.purpose or self.purpose.strip().lower() in ("unknown", "?"):
            errors.append("purpose is required")
        if not self.actors:
            errors.append("actors is required")
        if not self.inputs:
            errors.append("inputs is required")
        if not self.processing:
            errors.append("processing is required")
        if not self.downstream_consumers:
            errors.append("downstream_consumers is required (use type=unknown explicitly)")
        if self.status not in STATUS_RANK:
            errors.append("bad status: %s" % self.status)
        return errors

    def gate(self) -> str:
        if not self.purpose or self.purpose.strip().lower() in ("unknown", "?"):
            return "discover_purpose"
        consumers = [c for c in self.downstream_consumers if c.get("type") != "unknown"]
        if not consumers:
            return "discover_consumer"
        if all(c.get("status", "unknown") in ("unknown", "hypothesis") for c in consumers):
            return "discover_consumer"
        if any(c.get("status", "unknown") in ("inferred", "hypothesis") for c in consumers):
            return "verify_consumer"
        return "exploit"

    def to_node(self) -> Node:
        return Node(
            id=self.id or feature_id(self.url),
            type="Feature",
            props={
                "url": self.url,
                "purpose": self.purpose,
                "actors": self.actors,
                "inputs": self.inputs,
                "processing": self.processing,
                "storage": self.storage,
                "downstream_consumers": self.downstream_consumers,
                "observable_effects": self.observable_effects,
                "gate": self.gate(),
            },
            confidence=self.confidence,
            status=self.status,
            evidence=self.evidence,
            source="feature_card",
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FeatureCard":
        return cls(
            url=str(data.get("url") or ""),
            purpose=str(data.get("purpose") or ""),
            actors=list(data.get("actors") or []),
            inputs=list(data.get("inputs") or []),
            processing=str(data.get("processing") or ""),
            downstream_consumers=list(data.get("downstream_consumers") or []),
            observable_effects=list(data.get("observable_effects") or []),
            storage=str(data.get("storage") or ""),
            confidence=float(data.get("confidence") or 0.5),
            status=str(data.get("status") or "inferred"),
            evidence=list(data.get("evidence") or []),
            id=str(data.get("id") or ""),
        )


class GraphStore:
    """In-memory graph with JSON persistence and planner-oriented queries."""

    def __init__(self, path: str | pathlib.Path | None = None):
        self.path = pathlib.Path(path) if path else None
        self.nodes: dict[str, Node] = {}
        self.edges: dict[str, Edge] = {}
        self.events: list[dict[str, Any]] = []

    def _event(self, op: str, payload: dict[str, Any]) -> None:
        self.events.append({"ts": _now(), "op": op, "payload": payload})

    def upsert_node(self, node: Node | dict[str, Any]) -> Node:
        if not isinstance(node, Node):
            node = Node.from_dict(node)
        current = self.nodes.get(node.id)
        if current:
            current.merge(node)
            self._event("merge_node", {"id": node.id, "status": current.status})
            return current
        self.nodes[node.id] = node
        self._event("add_node", {"id": node.id, "type": node.type})
        return node

    def upsert_edge(self, edge: Edge | dict[str, Any]) -> Edge:
        if not isinstance(edge, Edge):
            edge = Edge.from_dict(edge)
        if edge.source not in self.nodes or edge.target not in self.nodes:
            raise ValueError("edge endpoints must exist: %s -> %s" % (edge.source, edge.target))
        current = self.edges.get("%s|%s|%s" % edge.key)
        if current:
            current.merge(edge)
            self._event("merge_edge", {"key": list(edge.key), "status": current.status})
            return current
        self.edges["%s|%s|%s" % edge.key] = edge
        self._event("add_edge", {"key": list(edge.key)})
        return edge

    def get(self, node_id: str) -> Node | None:
        return self.nodes.get(node_id)

    def add_feature(self, card: FeatureCard) -> Node:
        errors = card.validate()
        if errors:
            raise ValueError("invalid feature card: " + "; ".join(errors))
        node = self.upsert_node(card.to_node())
        for ev in card.evidence:
            if ev not in node.evidence:
                node.evidence.append(ev)
        self._materialize_feature(node, card)
        return node

    def _materialize_feature(self, feature: Node, card: FeatureCard) -> None:
        """Create actor/input/endpoint/consumer/evidence nodes and edges."""
        evidence = list(card.evidence)
        for actor in card.actors:
            aid = "actor:" + _slug(actor)
            self.upsert_node(Node(id=aid, type="Actor", props={"name": actor}, confidence=card.confidence, status=card.status, evidence=evidence, source="feature_card"))
            self.upsert_edge(Edge(source=feature.id, target=aid, type="related_to", status=card.status, confidence=card.confidence, evidence=evidence))
        endpoint = None
        m = re.match(r"\s*([A-Za-z]+)\s+(\S+)", card.processing or "")
        if m:
            method, path = m.group(1).upper(), m.group(2)
            eid = endpoint_id(method, path)
            endpoint = self.upsert_node(Node(id=eid, type="Endpoint", props={"method": method, "path": path}, confidence=card.confidence, status=card.status, evidence=evidence, source="feature_card"))
            self.upsert_edge(Edge(source=feature.id, target=eid, type="processed_by", status=card.status, confidence=card.confidence, evidence=evidence))
            self.upsert_edge(Edge(source=eid, target=feature.id, type="implements", status=card.status, confidence=card.confidence, evidence=evidence))
        for name in card.inputs:
            iid = "input:%s:%s" % (_slug(feature.id), _slug(name))
            self.upsert_node(Node(id=iid, type="Input", props={"name": name, "feature": feature.id}, confidence=card.confidence, status=card.status, evidence=evidence, source="feature_card"))
            self.upsert_edge(Edge(source=feature.id, target=iid, type="accepts", status=card.status, confidence=card.confidence, evidence=evidence))
            if endpoint:
                self.upsert_edge(Edge(source=iid, target=endpoint.id, type="processed_by", status=card.status, confidence=card.confidence, evidence=evidence))
        for c in card.downstream_consumers:
            ctype = str(c.get("type") or "unknown")
            role = str(c.get("role") or c.get("channel") or ctype)
            cid = "consumer:" + _slug(role)
            cstatus = str(c.get("status") or "unknown")
            self.upsert_node(Node(id=cid, type="Consumer", props={"type": ctype, "role": role}, confidence=float(c.get("confidence") or 0.0), status=cstatus, evidence=evidence, source="feature_card"))
            self.upsert_edge(Edge(source=feature.id, target=cid, type="consumed_by", status=cstatus, confidence=float(c.get("confidence") or 0.0), evidence=evidence))
        for effect in card.observable_effects:
            channel = str(effect.get("channel") or "unknown")
            cid = "consumer:" + _slug(channel)
            estatus = str(effect.get("status") or "hypothesis")
            self.upsert_node(Node(id=cid, type="Consumer", props={"type": "channel", "channel": channel}, confidence=float(effect.get("confidence") or 0.0), status=estatus, evidence=evidence, source="feature_card"))
            self.upsert_edge(Edge(source=feature.id, target=cid, type="consumed_by", status=estatus, confidence=float(effect.get("confidence") or 0.0), evidence=evidence))
        for ev in card.evidence:
            eid = evidence_id(ev)
            self.upsert_node(Node(id=eid, type="Evidence", props={"fact_id": ev}, confidence=1.0, status="observed", evidence=[ev], source="feature_card"))
            self.upsert_edge(Edge(source=feature.id, target=eid, type="supported_by", status="observed", confidence=1.0, evidence=[ev]))

    def features(self) -> list[Node]:
        return [n for n in self.nodes.values() if n.type == "Feature"]

    def features_without_consumer(self) -> list[Node]:
        return [n for n in self.features() if n.props.get("gate") in ("discover_purpose", "discover_consumer")]

    def features_needing_verification(self) -> list[Node]:
        return [n for n in self.features() if n.props.get("gate") == "verify_consumer"]

    def inferred_edges(self) -> list[Edge]:
        return [e for e in self.edges.values() if e.status in ("inferred", "hypothesis")]

    def credentials_without_access(self) -> list[Node]:
        creds = [n for n in self.nodes.values() if n.type == "Credential"]
        granted = {e.source for e in self.edges.values() if e.type == "grants" and e.status in ("observed", "confirmed")}
        return [c for c in creds if c.id not in granted]

    def hosts_without_root(self) -> list[Node]:
        return [n for n in self.nodes.values() if n.type == "Host" and not n.props.get("root_confirmed")]

    def open_hypotheses(self) -> list[Node]:
        return [n for n in self.nodes.values() if n.type == "Hypothesis" and n.status in ("proposed", "inferred", "observed")]

    def full_context(self) -> str:
        """Return every node and edge with full props (no truncation)."""
        lines = ["GRAPH FULL nodes=%d edges=%d" % (len(self.nodes), len(self.edges))]
        for n in sorted(self.nodes.values(), key=lambda x: x.id):
            lines.append(json.dumps(n.to_dict(), ensure_ascii=False))
        for e in sorted(self.edges.values(), key=lambda x: (x.type, x.source, x.target)):
            lines.append(json.dumps(e.to_dict(), ensure_ascii=False))
        return "\n".join(lines)

    def brief(self, max_items: int = 8) -> str:
        lines = ["GRAPH nodes=%d edges=%d" % (len(self.nodes), len(self.edges))]
        unresolved = self.features_without_consumer()[:max_items]
        if unresolved:
            lines.append("UNRESOLVED FEATURES")
            for n in unresolved:
                lines.append("- %s purpose=%s gate=%s" % (n.id, n.props.get("purpose"), n.props.get("gate")))
        verify = self.features_needing_verification()[:max_items]
        if verify:
            lines.append("FEATURES NEEDING CONSUMER VERIFICATION")
            for n in verify:
                lines.append("- %s consumer=%s" % (n.id, n.props.get("downstream_consumers")))
        inferred = self.inferred_edges()[:max_items]
        if inferred:
            lines.append("INFERRED EDGES")
            for e in inferred:
                lines.append("- %s --%s--> %s (%s)" % (e.source, e.type, e.target, e.status))
        creds = self.credentials_without_access()[:max_items]
        if creds:
            lines.append("CREDENTIALS WITHOUT ACCESS")
            for n in creds:
                lines.append("- %s %s" % (n.id, n.props.get("secret", "")))
        hosts = self.hosts_without_root()[:max_items]
        if hosts:
            lines.append("HOSTS WITHOUT ROOT")
            for n in hosts:
                lines.append("- %s root_confirmed=%s" % (n.id, n.props.get("root_confirmed", False)))
        hyps = self.open_hypotheses()[:max_items]
        if hyps:
            lines.append("OPEN HYPOTHESES")
            for n in hyps:
                lines.append("- %s %s" % (n.id, n.props.get("claim", "")))
        return "\n".join(lines)

    def ingest_board(self, board_path: str | pathlib.Path) -> int:
        """Ingest prose facts as Note nodes; structured feature facts become Feature cards."""
        count = 0
        p = pathlib.Path(board_path)
        if not p.exists():
            return 0
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                f = json.loads(line)
            except Exception:
                continue
            fid = str(f.get("id") or "fact-%d" % count)
            content = f.get("content") or ""
            card_data = None
            if f.get("kind") == "feature":
                if isinstance(content, dict):
                    card_data = content
                else:
                    try:
                        parsed = json.loads(content)
                        if isinstance(parsed, dict):
                            card_data = parsed
                    except Exception:
                        card_data = None
            if card_data:
                card = FeatureCard.from_dict(card_data)
                card.evidence = list(dict.fromkeys(card.evidence + [fid]))
                try:
                    self.add_feature(card)
                    count += 1
                    continue
                except ValueError:
                    pass
            node = Node(
                id="note:" + _slug(fid),
                type="Note",
                props={
                    "fact_id": fid,
                    "kind": f.get("kind") or "",
                    "content": content,
                    "source": f.get("source") or f.get("produced_by") or "",
                    "tags": f.get("tags") or [],
                },
                confidence=1.0 if f.get("evidence_status") in ("accepted", "accepted_receipt") else 0.6,
                status="observed" if f.get("evidence_status") in ("accepted", "accepted_receipt") else "inferred",
                evidence=[fid],
                source="board",
            )
            self.upsert_node(node)
            count += 1
        return count

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [e.to_dict() for e in self.edges.values()],
            "events": self.events,
        }

    def save(self, path: str | pathlib.Path | None = None) -> pathlib.Path:
        target = pathlib.Path(path) if path else self.path
        if not target:
            raise ValueError("no output path")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | pathlib.Path) -> "GraphStore":
        p = pathlib.Path(path)
        data = json.loads(p.read_text(encoding="utf-8"))
        store = cls(p)
        for item in data.get("nodes", []):
            store.upsert_node(Node.from_dict(item))
        for item in data.get("edges", []):
            store.upsert_edge(Edge.from_dict(item))
        store.events = list(data.get("events", []))
        return store

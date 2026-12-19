"""验证者的行为测试 —— 它给出的标签会喂给规则表，所以必须可靠。"""
from __future__ import annotations

import json
from pathlib import Path

from agentlab.verify import verify_run, verify_task


def write_run(tmp: Path, facts, tasks):
    (tmp / "board.jsonl").write_text("\n".join(json.dumps(f, ensure_ascii=False) for f in facts) + "\n", encoding="utf-8")
    (tmp / "tasks.jsonl").write_text("\n".join(json.dumps(t, ensure_ascii=False) for t in tasks) + "\n", encoding="utf-8")


def test_supported_when_owns_its_facts(tmp_path: Path):
    write_run(tmp_path,
              [{"id": "f001", "kind": "host", "content": "10.0.0.1", "produced_by": "t001"}],
              [{"id": "t001", "title": "扫描", "status": "done", "result": "扫完了",
                "from_facts": [], "produced": ["f001"]}])
    vs = verify_run(tmp_path)
    assert vs[0]["verdict"] == "supported", vs[0]


def test_foreign_fact_is_not_counted(tmp_path: Path):
    """★ 回归：t002 产出的 f002 不该算给同时段在跑的 t001。"""
    write_run(tmp_path,
              [{"id": "f001", "kind": "host", "content": "a", "produced_by": "t001"},
               {"id": "f002", "kind": "host", "content": "b", "produced_by": "t002"}],
              [{"id": "t001", "title": "扫", "status": "done", "result": "x",
                "from_facts": [], "produced": ["f001", "f002"]}])
    vs = verify_run(tmp_path)
    assert vs[0]["facts_own"] == ["f001"]
    assert vs[0]["facts_foreign"] == ["f002"]
    assert vs[0]["verdict"] in ("uncertain", "supported")


def test_done_without_facts_is_unsupported(tmp_path: Path):
    write_run(tmp_path, [],
              [{"id": "t001", "title": "扫", "status": "done", "result": "说做完了",
                "from_facts": [], "produced": []}])
    vs = verify_run(tmp_path)
    assert vs[0]["verdict"] == "unsupported"


def test_missing_ref_is_unsupported(tmp_path: Path):
    write_run(tmp_path, [],
              [{"id": "t001", "title": "扫", "status": "done", "result": "x",
                "from_facts": ["f999"], "produced": []}])
    vs = verify_run(tmp_path)
    assert vs[0]["verdict"] == "unsupported"
    assert "不存在" in vs[0]["reason"]


def test_failed_with_facts_is_partial(tmp_path: Path):
    write_run(tmp_path,
              [{"id": "f001", "kind": "host", "content": "a", "produced_by": "t001"}],
              [{"id": "t001", "title": "扫", "status": "failed", "result": "超时",
                "from_facts": [], "produced": ["f001"]}])
    vs = verify_run(tmp_path)
    assert vs[0]["verdict"] == "partially_supported"


def test_duplicate_title_flagged(tmp_path: Path):
    write_run(tmp_path, [],
              [{"id": "t001", "title": "登录注入", "status": "done", "result": "x",
                "from_facts": [], "produced": []},
               {"id": "t002", "title": "登录注入", "status": "done", "result": "y",
                "from_facts": [], "produced": []}])
    vs = verify_run(tmp_path)
    assert vs[1]["checks"][3]["name"] == "no_duplicate_title"
    assert vs[1]["checks"][3]["ok"] is False
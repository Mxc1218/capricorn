import json
import subprocess
import sys
from pathlib import Path

import pytest

from research_kernel.fake_environment import FakeEnvironment
from research_kernel.generic_agent import GenericAgent
from research_kernel.models import Cause,Intent,Status
from research_kernel.runtime import Runtime


def test_only_step_access_and_no_entities_at_start():
    world=FakeEnvironment()
    class Interface:
        __slots__=()
        def step(self,intent,version):
            return world.step(intent,version)
    r=Runtime(Interface())
    assert not r.store.entities() and not r.store.facts and not r.store.observations
    assert r.graph[r.root].children==("Q2",)
    r.tick()
    assert not any(f.atom.predicate=="goal" for f in r.store.facts)
    assert r.run()["status"]=="supported"


def test_unified_agents_no_fixed_roles():
    r=Runtime(FakeEnvironment(),agents=4)
    assert all(type(a) is GenericAgent and set(vars(a))=={"name"} for a in r.agents)
    assert all(all(callable(getattr(a,x)) for x in ("explore","infer","choose","verify_target")) for a in r.agents)


def test_cross_branch_hypothesis_and_four_causes():
    r=Runtime(FakeEnvironment())
    result=r.run()
    assert {q.cause for q in r.graph}==set(Cause)
    assert "refuted" in result["verdicts"].values()
    assert any(q.status==Status.SUSPENDED and q.cause==Cause.UNCERTAIN for q in r.graph.history)
    assert any(q.status==Status.OPEN and q.cause==Cause.UNCERTAIN and q.entity for q in r.graph.history)
    for h in r.store.hypotheses:
        if h.claim.predicate=="opened_by":
            assert len({r.store.fact(x).origin for x in h.support})==2
            assert any(set(h.support)<=set(i["id"] for i in c["selected"]) for c in result["contexts"])


def test_lookup_before_read_and_guard_stale_action():
    env=FakeEnvironment()
    with pytest.raises(ValueError):
        env.step(Intent("open","nonexistent"),0)
    _,raw=env.step(Intent("look"),0)
    box=next(x for x,p,v in json.loads(raw)["facts"] if p=="offers" and v=="open")
    env.step(Intent("open",box),0)
    with pytest.raises(ValueError):
        env.step(Intent("look"),0)


def test_mutations_invalidate_read_and_open():
    r=Runtime(FakeEnvironment())
    r.run()
    assert any(a.intent.verb=="open" and a.after>a.before for a in r.store.actions)
    assert sum(a.intent.verb=="read" and a.after>a.before for a in r.store.actions)==2
    assert all(r.store.stale(f.id) for f in r.store.facts if f.atom.value=="unread")
    assert r.store.observations[-1].action.intent.target==r.goal


def test_budget_never_overruns():
    for budget in range(10):
        r=Runtime(FakeEnvironment(),budget=budget)
        result=r.run()
        assert len(r.store.actions)+result["remaining"]==budget
        if budget<8:
            assert result["goal"] is None and result["status"]=="inconclusive"


@pytest.mark.parametrize("seed",[0,1,2,4,17,57,1337])
def test_changed_layout(seed):
    r=Runtime(FakeEnvironment(seed),agents=1+seed%4)
    assert r.run()["status"]=="supported"


def test_no_false_confirmation_on_no_evidence():
    r=Runtime(FakeEnvironment(),budget=2)
    assert r.run()["status"]=="inconclusive"
    assert not r.store.hypotheses


def test_cli(tmp_path):
    target=tmp_path/"demo.json"
    cmd=[sys.executable,"-m","research_kernel.cli","--demo","--trace",str(target)]
    p=subprocess.run(cmd,cwd=Path(__file__).resolve().parents[1],capture_output=True)
    assert p.returncode==0,p.stderr
    data=json.loads(target.read_text(encoding="utf8"))
    assert data["goal"] and data["contexts"] and data["question_history"]

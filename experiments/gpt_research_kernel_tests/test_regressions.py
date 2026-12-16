"""窗口压缩、旧前提失效与验证器隔离的回归用例。"""
import json
import pytest

from research_kernel.models import Atom,Intent,Action,Hypothesis
from research_kernel.store import WorldStore
from research_kernel.runtime import Runtime
from research_kernel.fake_environment import FakeEnvironment
from research_kernel.verifier import project,Verifier


@pytest.mark.parametrize("seed,window,extras",[(1,2,1),(3,2,12),(4,3,5),(0,4,1),(10,6,12)])
def test_bounded_context_recovers_unseen_rival(seed,window,extras):
    r=Runtime(FakeEnvironment(seed,extra_boxes=extras),budget=40,window=window)
    s=r.run()
    assert s["status"]=="supported"
    assert max(len(c["selected"]) for c in s["contexts"])<=window
    if seed==1:
        assert "refuted" in s["verdicts"].values()
        assert any(x["coverage"]["joined_ids"] for x in s["contexts"])


def test_one_slot_cannot_infer_a_pair():
    s=Runtime(FakeEnvironment(),window=1).run()
    assert s["status"]=="inconclusive"
    assert all(x["intent"]["verb"]!="try" for x in s["trace"] if x["kind"]=="action")


def test_no_world_graph_in_agent_or_verifier_inputs():
    s=WorldStore()
    a=Action(Intent("look"),0,0)
    facts=s.record(a,json.dumps({"facts":[["x","open","yes"],["unrelated","name","private"]]}))
    h=Hypothesis("h",facts[0].atom,("F1",))
    packet=project(s,h)
    assert packet.support==(Atom("x","open","yes"),)
    assert "private" not in repr(packet)
    assert Verifier().verify(packet)=="supported"


def test_assumption_expiry_reopens_verdict():
    s=WorldStore()
    a=Action(Intent("look"),0,0)
    f,g=s.record(a,json.dumps({"facts":[["x","open","yes"],["pass","state","current"]]}))
    h=Hypothesis("h",f.atom,(f.id,),assumptions=(g.atom,))
    assert Verifier().verify(project(s,h))=="supported"
    s.record(Action(Intent("read","pass"),0,1,(g.atom.slot,)),
             '{"facts":[["pass","state","used"]]}')
    assert Verifier().verify(project(s,h))=="inconclusive"

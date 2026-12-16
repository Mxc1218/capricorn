import json
from dataclasses import fields
import pytest
from research_kernel.models import Action,Atom,Cause,Hypothesis,Intent,Question
from research_kernel.store import WorldStore
from research_kernel.context_builder import ContextBuilder
from research_kernel.verifier import Verifier,Packet,project


def put(s,*atoms,changes=()):
    return s.record(Action(Intent("read"),s.version,s.version+bool(changes),changes),
                    json.dumps({"facts":atoms}),"branch"+str(len(s.observations)))


def test_context_records_all_six_signals():
    s=WorldStore()
    a,=put(s,("k","mark","amber"))
    b,=put(s,("d","requires","amber"))
    c=s.derive(Atom("k","fits","d"),[a.id,b.id])
    d,=put(s,("k","rejected_by","d"))
    h=Hypothesis("H",Atom("d","opened_by","k"),(c.id,),(d.id,))
    ctx=ContextBuilder().build(s,Question("Q","?",Cause.CONFLICT,"d"),4,h)
    assert set(ctx.coverage["by_reason"])=={"direct","recent","low_coverage","relation","counterevidence","dependency"}
    assert all(ctx.coverage["by_reason"].values())
    assert ctx.coverage["fraction"]==1 and len(ctx.coverage["branches"])==3
    assert all(row.reasons for row in ctx.selected)


def test_counterevidence_beats_similarity():
    s=WorldStore()
    d,=put(s,("symbol","invalid","yes"))
    a,=put(s,("name","name","name"))
    h=Hypothesis("H",a.atom,(a.id,),kill_criteria=(d.atom,))
    ctx=ContextBuilder().build(s,Question("Q","name",Cause.CONFLICT,"name"),1,h)
    assert ctx.facts==(d,)


def test_coverage_rotates():
    s=WorldStore()
    put(s,("a","text","one"),("b","text","two"),("c","text","three"))
    builder=ContextBuilder()
    q=Question("Q","?",Cause.UNCERTAIN)
    ids={builder.build(s,q,1).facts[0].id for _ in range(3)}
    assert len(ids)==3


def test_context_excludes_stale():
    s=WorldStore()
    f,=put(s,("a","state","old"))
    put(s,("a","state","new"),changes=(("a","state"),))
    q=Question("Q","?",Cause.UNCERTAIN,evidence=(f.id,))
    assert f not in ContextBuilder().build(s,q).facts
    assert not ContextBuilder().build(s,q,0).selected


def test_verifier_input_exact_allowlist():
    assert [f.name for f in fields(Packet)]==["claim","support","assumptions","predictions","kill_criteria"]
    assert not hasattr(Verifier(),"__dict__")


def test_no_self_proving_inference():
    s=WorldStore()
    a,=put(s,("a","mark","blue"))
    d=s.derive(Atom("a","chosen","yes"),[a.id])
    h=Hypothesis("H",d.atom,(d.id,))
    pkt=project(s,h)
    assert not pkt.support and Verifier().verify(pkt)=="inconclusive"


def test_omitted_counterevidence_still_refutes():
    s=WorldStore()
    good,bad=put(s,("x","match","yes"),("x","breaks","yes"))
    h=Hypothesis("H",good.atom,(good.id,),kill_criteria=(bad.atom,))
    assert Verifier().verify(project(s,h))=="refuted"


def test_verification_expires_after_side_effect():
    s=WorldStore()
    a,=put(s,("n","state","unread"))
    h=Hypothesis("H",a.atom,(a.id,))
    assert Verifier().verify(project(s,h))=="supported"
    put(s,("n","state","read"),changes=(a.atom.slot,))
    assert Verifier().verify(project(s,h))=="inconclusive"


@pytest.mark.parametrize("missing",["assumptions","predictions"])
def test_required_conditions(missing):
    s=WorldStore()
    a,=put(s,("a","p","1"))
    h=Hypothesis("H",a.atom,(a.id,),**{missing:(Atom("b","q","1"),)})
    assert Verifier().verify(project(s,h))=="inconclusive"

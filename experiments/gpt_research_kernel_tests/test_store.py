from dataclasses import FrozenInstanceError
import json
import pytest

from research_kernel.models import Action, Atom, Intent
from research_kernel.store import WorldStore


def push(s, triples, changes=()):
    a = Action(Intent("measure"), s.version, s.version+int(bool(changes)), changes)
    return s.record(a,json.dumps({"facts":triples}),"branch")


def test_no_prior_graph():
    s=WorldStore()
    assert not s.entities() and not s.facts and not s.observations and not s.hypotheses


def test_append_only_and_raw_exact():
    s=WorldStore()
    raw=' { "facts" : [["a", "type", "box"]] } '
    a=Action(Intent("look"),0,0)
    s.record(a,raw)
    old=s.observations
    s.record(a,raw)
    assert s.observations[0].raw==raw and len(old)==1 and len(s.observations)==2
    with pytest.raises(FrozenInstanceError):
        old[0].raw="fake"
    with pytest.raises(AttributeError):
        s.observations.pop()


def test_observation_is_atomic():
    s=WorldStore()
    with pytest.raises(ValueError):
        push(s,[["x","p","v"],["bad"]],[("x","p")])
    assert s.version==0 and not s.facts and not s.actions


def test_independent_slot_and_historical_view():
    s=WorldStore()
    a,b=push(s,[("x","type","box"),("x","state","closed")])
    new,=push(s,[("x","state","open")],[("x","state")])
    assert s.current(0)==(a,b)
    assert s.current()==(a,new)
    assert s.observation_status("O1")=="partial"
    assert s.stale(b.id) and not s.stale(a.id)
    assert len(s.facts)==3 and s.version==1


def test_invalidate_without_replacement():
    s=WorldStore()
    push(s,[("door","offers","read")])
    push(s,[],[("door","offers")])
    assert s.observation_status("O1")=="stale"
    assert not s.current()


def test_stale_propagates_through_two_hops_only():
    s=WorldStore()
    x,y=push(s,[("x","state","closed"),("y","p","1")])
    u=s.derive(Atom("a","p","1"),[x.id,y.id])
    v=s.derive(Atom("b","p","1"),[u.id])
    w=s.derive(Atom("w","p","1"),[y.id])
    assert s.sources(v.id)=={"O1"}
    push(s,[("x","state","open")],[("x","state")])
    assert s.stale(u.id) and s.stale(v.id) and not s.stale(w.id)
    with pytest.raises(ValueError):
        s.derive(Atom("z","p","1"),[v.id])


def test_same_value_does_not_revive_old_inference():
    s=WorldStore()
    a,=push(s,[("x","state","closed")])
    d=s.derive(Atom("x","maybe","unseen"),[a.id])
    push(s,[("x","state","open")],[("x","state")])
    push(s,[("x","state","closed")],[("x","state")])
    assert s.stale(d.id) and s.stale(a.id) and s.version==2


def test_cannot_record_old_receipt():
    s=WorldStore()
    push(s,[],[("x","y")])
    with pytest.raises(ValueError):
        s.record(Action(Intent("look"),0,0),'{"facts":[]}')
    assert len(s.observations)==1


def test_side_effect_requires_version():
    with pytest.raises(ValueError):
        Action(Intent("open"),0,0,(("x","state"),))
    with pytest.raises(ValueError):
        Action(Intent("look"),0,1)


def test_unknown_deps_never_silently_accepted():
    s=WorldStore()
    with pytest.raises(KeyError):
        s.derive(Atom("x","is","1"),["F1"])
    with pytest.raises(ValueError):
        s.derive(Atom("x","is","1"),[])

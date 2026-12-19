import pytest
from research_kernel.models import Cause,Status
from research_kernel.question_graph import QuestionGraph

U=Cause.UNCERTAIN


def test_links_and_history():
    g=QuestionGraph()
    a=g.add("root",U)
    b=g.add("next",Cause.UNEXPLAINED,parents=[a.id])
    assert g[a.id].children==(b.id,) and not a.children
    assert b.parents==(a.id,) and g.history[0]==a


def test_merge_rewires_both_directions_and_archive():
    g=QuestionGraph()
    a=g.add("a",U)
    b=g.add("b",U)
    x=g.add("check",U,parents=[a.id],evidence=["F1"],budget=2)
    y=g.add("same",U,parents=[b.id],evidence=["F2"],budget=3)
    z=g.add("z",U,parents=[y.id])
    new=g.merge(x.id,y.id)
    assert new.parents==(a.id,b.id) and g[b.id].children==(x.id,)
    assert new.children==(z.id,) and g[z.id].parents==(x.id,)
    assert new.evidence==("F1","F2") and new.budget==3
    assert g[y.id].status==Status.MERGED and g[y.id].merged_into==x.id
    with pytest.raises(ValueError):
        g.reopen(y.id)


def test_no_merge_cycle():
    g=QuestionGraph()
    a=g.add("a",U)
    b=g.add("b",U,parents=[a.id])
    c=g.add("c",U,parents=[b.id])
    with pytest.raises(ValueError):
        g.merge(a.id,c.id)
    assert g[c.id].parents==(b.id,)


@pytest.mark.parametrize("method",["prune","suspend","resolve"])
def test_reopen(method):
    g=QuestionGraph()
    q=g.add("q",U,budget=1,freedom=.7)
    getattr(g,method)(q.id)
    assert g[q.id].status!=Status.OPEN
    with pytest.raises(ValueError):
        g.charge(q.id,1)
    restored=g.reopen(q.id,evidence=["F1"],extra=1)
    assert restored.budget==2 and restored.freedom==.7 and restored.status==Status.OPEN


def test_budget_bounds():
    g=QuestionGraph()
    q=g.add("q",U,budget=1)
    g.charge(q.id,1)
    with pytest.raises(ValueError):
        g.charge(q.id,1)
    with pytest.raises(ValueError):
        g.add("no",U,freedom=2)

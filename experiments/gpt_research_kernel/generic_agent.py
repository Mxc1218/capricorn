"""统一、无角色的策略。仅消费可见语义，不读环境或固定实体名。"""
from .models import Atom, Hypothesis, Intent


class GenericAgent:
    def __init__(self, name):
        self.name = name

    def explore(self, context):
        for f in context.facts:
            if f.atom.predicate == "offers":
                yield Intent(f.atom.value, f.atom.subject), f.id

    def infer(self, context):
        # 标记相同只产生候选，不能证明门已打开。
        for req in context.facts:
            if req.atom.predicate != "requires":
                continue
            for key in context.facts:
                if key.atom.predicate != "mark" or key.atom.value != req.atom.value:
                    continue
                gate, tool = req.atom.subject, key.atom.subject
                yield Hypothesis(
                    id=f"H:{req.id}:{key.id}",
                    claim=Atom(gate,"opened_by",tool),
                    support=(req.id,key.id),
                    assumptions=(req.atom,key.atom),
                    predictions=(Atom(gate,"state","open"),),
                    kill_criteria=(Atom(tool,"rejected_by",gate),)
                )

    def choose(self, question, context):
        if question.budget < 1:
            return None
        intent = question.intent
        if not intent:
            return None
        atoms = {f.atom for f in context.facts}
        if intent.verb == "look":
            return intent
        if intent.verb == "try":
            a = Atom(intent.target,"state","open")
            if a in atoms or Atom(intent.item,"rejected_by",intent.target) in atoms:
                return None
            return intent if any(h.claim == Atom(intent.target,"opened_by",intent.item)
                                 for h in self.infer(context)) else None
        if Atom(intent.target,"offers",intent.verb) in atoms:
            return intent
        return None

    def verify_target(self, context):
        for f in context.facts:
            a = f.atom
            if a.predicate=="goal" and a.value=="confirmed":
                yield Hypothesis("G:"+f.id, a, (f.id,),
                                 predictions=(Atom(a.subject,"state","read"),),
                                 kill_criteria=(Atom(a.subject,"goal","absent"),))

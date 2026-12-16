"""隔离的玩具世界。调用者只获得 step 返回的动作回执和原始文本。"""
import json
from random import Random
from .models import Action


class FakeEnvironment:
    def __init__(self, seed=0, *, faulty=True, extra_boxes=1):
        if extra_boxes < 0:
            raise ValueError("negative extra boxes")
        rng = Random(seed)
        def name():
            return f"x{rng.getrandbits(40):010x}"
        self._version = 0
        self._door, self._target, self._note = name(), name(), name()
        self._match = name()
        self._boxes = {}
        self._keys = {}
        self._good = name()
        if faulty:
            self._keys[name()] = self._match
        self._keys[self._good] = self._match
        for _ in range(extra_boxes):
            self._keys[name()] = name()
        items = list(self._keys) + [self._note]
        rng.shuffle(items)
        self._boxes = {name(): x for x in items}
        self._opened, self._visible, self._read = set(), set(), set()

    def step(self, intent, version):
        if version != self._version:
            raise ValueError("stale request; no operation performed")
        f, changed = [], []
        t, item = intent.target, intent.item
        if intent.verb == "look" and not t and not item:
            for b in self._boxes:
                self._visible.add(b)
                f.extend([("here","contains",b),(b,"type","box")])
                if b not in self._opened:
                    f.extend([(b,"state","closed"),(b,"offers","open")])
            d = self._door
            self._visible.add(d)
            f.extend([("here","contains",d),(d,"type","door")])
            if d not in self._opened:
                f.append((d,"state","locked"))
        elif t not in self._visible:
            raise ValueError("target not observed")
        elif intent.verb == "open" and t in self._boxes and t not in self._opened and not item:
            self._opened.add(t)
            changed = [(t,"state"),(t,"offers")]
            inside = self._boxes[t]
            self._visible.add(inside)
            f.extend([(t,"state","open"),(t,"contains",inside)])
            if inside == self._note:
                f.extend([(inside,"type","note"),(inside,"state","unread"),(inside,"offers","read")])
            else:
                f.extend([(inside,"type","key"),(inside,"mark",self._keys[inside])])
        elif intent.verb == "read" and t in (self._note,self._target) and t not in self._read and not item:
            self._read.add(t)
            changed = [(t,"state"),(t,"offers")]
            f.append((t,"state","read"))
            if t == self._note:
                f.extend([(t,"about",self._door),(self._door,"requires",self._match)])
            else:
                f.append((t,"goal","confirmed"))
        elif intent.verb == "try" and t == self._door and t not in self._opened and item in self._visible and item in self._keys:
            if item != self._good:
                f.append((item,"rejected_by",t))
            else:
                self._opened.add(t)
                changed = [(t,"state")]
                goal = self._target
                self._visible.add(goal)
                f.extend([(t,"state","open"),(t,"opened_by",item),(t,"contains",goal),
                          (goal,"type","sealed"),(goal,"state","unread"),(goal,"offers","read")])
        else:
            raise ValueError("unavailable action")
        self._version += int(bool(changed))
        receipt = Action(intent, version, self._version, tuple(changed))
        return receipt,json.dumps({"facts":f},ensure_ascii=False)

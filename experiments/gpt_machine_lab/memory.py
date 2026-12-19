"""只追加的诊断记录。证据版本、推断依赖和检查进度保存在同一个 SQLite 文件。"""
import json
import sqlite3
from pathlib import Path


class Journal:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path))
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS steps (
              id INTEGER PRIMARY KEY, kind TEXT, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS notes (
              id TEXT PRIMARY KEY, item TEXT, instant TEXT, origin TEXT, raw TEXT);
            CREATE INDEX IF NOT EXISTS by_item ON notes(item,instant);
        """)
        self.db.commit()

    def commit(self, kind, state, records=()):
        with self.db:
            self.db.executemany("INSERT INTO notes VALUES(?,?,?,?,?)",records)
            self.db.execute("INSERT INTO steps(kind,payload) VALUES(?,?)",
                            (kind,json.dumps(state,ensure_ascii=False)))

    def latest(self):
        row=self.db.execute("SELECT payload FROM steps ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else None

    def search(self, term, limit=8):
        return self.db.execute("SELECT id,item,instant,origin,raw FROM notes WHERE instr(raw,?)>0 ORDER BY rowid DESC LIMIT ?",
                               (term,limit)).fetchall()

    def close(self):
        self.db.close()


class Dependencies:
    """一个判断可有多组替代依据，任一完整组有效即可。不能循环自证。"""
    def __init__(self, nodes=None):
        self.nodes = {} if nodes is None else nodes

    def add(self, key, text, *supports):
        if key in self.nodes:
            raise ValueError("不得覆盖历史记录")
        for group in supports:
            if not group or not all(x in self.nodes for x in group):
                raise ValueError("引用缺失或循环")
        self.nodes[key] = dict(text=text, supports=list(supports), active=True, withdrawn=False)
        self._refresh()

    def _refresh(self):
        for node in self.nodes.values():
            groups = node["supports"]
            node["active"] = not node["withdrawn"] and (not groups or any(
                all(self.nodes[k]["active"] for k in group) for group in groups))

    def revoke(self, key):
        previous=[k for k,n in self.nodes.items() if n["active"]]
        self.nodes[key]["withdrawn"]=True
        self._refresh()
        return [k for k in previous if not self.nodes[k]["active"]]

    def leaves(self,key):
        node=self.nodes[key]
        if not node["active"]:
            return []
        if not node["supports"]:
            return [key]
        return list(dict.fromkeys(e for g in node["supports"]
                      if all(self.nodes[k]["active"] for k in g) for k in g for e in self.leaves(k)))

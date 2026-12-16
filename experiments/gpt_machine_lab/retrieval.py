"""中文词组与概念扩展检索。原始资料不参与自动扣分或确证，需经测量复核。"""
from functools import lru_cache
import re
import math
from collections import Counter


@lru_cache(maxsize=16384)
def extract(text):
    english=re.findall(r"[a-z0-9_]+",text.lower())
    chinese=re.findall(r"[\u4e00-\u9fff]+",text)
    return set(english+[p[i:i+2] for p in chinese for i in range(max(1,len(p)-1))])


class Library:
    def __init__(self,db,groups=()):
        self.db=db
        self.groups=list(groups)+[["CPU","处理器","计算排队"],["缓存","工作集","内存","换入"],
             ["延迟","耗时","响应慢","等待"],["积压","队列","排队"],["磁盘","存储","写入"]]
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS library USING fts5(terms,origin UNINDEXED,body UNINDEXED)")

    def put(self,items):
        self.db.executemany("INSERT INTO library VALUES (?,?,?)",
                            ((" ".join(sorted(extract(text))),source,text) for source,text in items))

    def lexical(self,query,limit=5):
        terms=extract(query).copy()
        for group in self.groups:
            if any(x.lower() in query.lower() for x in group):
                terms.update(extract(" ".join(group)))
        if not terms:
            return []
        sql="SELECT origin,body FROM library WHERE terms MATCH ? ORDER BY rank,rowid LIMIT ?"
        q=" OR ".join('"'+x+'"' for x in sorted(terms)[:36])
        return self.db.execute(sql,(q,limit)).fetchall()

    def vector(self,text):
        words=Counter(extract(text))
        for i,group in enumerate(self.groups):
            if any(x.lower() in text.lower() for x in group):
                words["@"+str(i)]=3
        norm=math.sqrt(sum(v*v for v in words.values())) or 1
        return {k:v/norm for k,v in words.items()}

    def find(self,query,limit=5):
        # 字符和概念稀疏向量，局部伪相关反馈；FTS 先召回，避免把全库载入内存。
        seed=self.lexical(query,max(15,limit))
        if not seed:
            return []
        vec=self.vector(query)
        expand=Counter()
        for _,text in seed[:3]:
            context=self.vector(text[:450])
            for word,value in context.items():
                if word not in vec and not word.startswith("@") and not word.isdigit():
                    expand[word]+=value
        extra=[word for word,_ in expand.most_common(6)]
        for word in extra:
            vec[word]=.18*expand[word]
        found=dict(seed)
        if extra:
            found.update(self.lexical(" ".join(extra),max(12,limit)))
        def score(pair):
            row,text=pair
            other=self.vector(text[:800])
            return sum(weight*other.get(k,0) for k,weight in vec.items())
        return sorted(found.items(),key=score,reverse=True)[:limit]

"""完全本地、无脚本的可追溯调查报告。"""
from html import escape


def page(r):
    def h(v):
        return escape(str(v))
    def links(ids):
        return ' '.join(f'<a href="#{h(i)}">{h(i)}</a>' for i in ids)
    def cards(items):
        return ''.join(f'<p>{h(c["text"])} {links(c["refs"])}</p>' for c in items) or '<p>暂无</p>'
    stats = [("调查轮次",r["turns"]),("行动次数",len(r["records"])-1),
             ("消耗 / 预算",f'{r["initial"]-r["left"]} / {r["initial"]}'),("模型调用 / 失败",f'{r["calls"]} / {r["errors"]}')]
    top = ''.join(f'<div>{k}<strong>{v}</strong></div>' for k,v in stats)
    records = ''
    for x in r["records"]:
        records += f"""<article id="{h(x['id'])}"><small>{h(x['id'])}　·　v{x['version']}　·　{h(x['when'])}</small>
        <b>{h(x['subject'] or '初始资料')}</b><div>{h(x['question'])}</div><p>{h(x['raw'])}</p>
        <small>字段 {h(x['facts'])}　替代旧记录 {links(set(x['invalid'].values())) or '无'}</small></article>"""
    steps = ''
    for e in r["events"]:
        p = e.get("proposal")
        more = ''
        if p:
            more = f'<small>　{h(p["source"])} {h(p["error"])}　阅读 {links(p["evidence"])}</small>'
        steps += f'<tr><td>{e["turn"]:02}</td><td>{h(e["kind"])}</td><td>{h(e["text"])}{more}</td><td>{e["left"]}</td></tr>'
    tasks = ''.join(f'<p>第{j["created"]}轮 · {j["state"]}　{h(j["subject"])}　{h(j.get("asked",j["prompt"]))}　{links(j["links"])} → {links([j["result"]]) if "result" in j else "待查"}</p>' for j in r["jobs"].values())
    pairs = ''.join(f'<li>{links([a,b])}　{h("、".join(tags))}</li>' for a,b,tags in r["connections"])
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <style>
    *{box-sizing:border-box}body{margin:0;background:#f6f4ee;font:16px/1.75 "Microsoft YaHei",sans-serif;color:#19373c;overflow-wrap:anywhere}
    main{max-width:970px;margin:auto;padding:32px 5%}header{padding:30px;background:#103f42;color:#fff;border-radius:14px}
    h1{font-size:clamp(23px,5vw,36px);margin:10px 0}header small{color:#abdacf}h2{font-size:20px;margin-top:28px}
    .stats{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:18px 0}.stats div,article,.box,details{background:white;border-radius:9px;padding:16px;margin-bottom:9px}
    .stats div,small{font-size:13px;color:#486365}strong{font-size:22px;color:#1c5358}strong,b{display:block}
    .box{border-left:4px solid #cf8439}.box b{font-size:18px}a{color:#06665e;text-decoration:underline;text-underline-offset:3px}
    article:target{outline:3px solid #ce8847}p{margin:8px 0}summary{cursor:pointer;font-weight:bold}
    nav{margin:16px 0}nav a{margin-right:20px}table{font-size:14px;width:100%;border-collapse:collapse}
    td,th{padding:8px 4px;border-bottom:1px solid #d7deda;text-align:left;vertical-align:top}td:nth-child(2){min-width:70px}
    @media(max-width:640px){.stats{grid-template-columns:1fr 1fr}main{padding:16px}header{padding:18px}}
    </style>""" + f"""<title>{h(r['title'])} · 调查记录</title><main>
    <header><small>侦探事务所　 /　{h(r['mode'])} {h(r['model'])}　 /　{r['workers']} 位助手</small>
    <h1>{h(r['title'])}</h1>{h(r['goal'])}</header>
    <nav><a href="#answer">结论</a><a href="#work">任务</a><a href="#log">过程</a><a href="#records">原文</a></nav>
    <div class="stats">{top}</div><div class="box" id="answer"><b>{h(r['status'])} · {h(r['stop'])}</b>
    <p>{h(r['answer'] or '目前没有足够的依据。')}</p>相关记录　{links(r['refs']) or '暂无'}<p>{h('、'.join(r['missing']))}</p></div>
    <h2>竞争解释</h2>{h(' / '.join(r['hypotheses']))}
    <h2>当前判断</h2>{cards(r['claims'])}
    <details><summary>已替换的判断 · {len(r['archive'])}</summary>{cards(r['archive'])}</details>
    <details><summary>跨记录的共同标签 · 只供查找</summary><ul>{pairs}</ul></details>
    <h2 id="work">问题从哪里来</h2><div class="box">{tasks}</div>
    <h2 id="log">调查过程</h2><table><thead><tr><th>轮</th><th>环节</th><th>内容</th><th>余额</th></tr></thead><tbody>{steps}</tbody></table>
    <h2 id="records">原始记录</h2>{records}<a href="#answer">返回判断</a></main></html>"""

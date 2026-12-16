"""两个可复现的调查样例。私有反馈仅在执行动作后交给引擎。"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Action:
    key: str
    subject: str
    prompt: str
    tags: tuple
    value: int = 5
    cost: int = 2
    write: bool = False


@dataclass
class Reply:
    raw: str
    facts: dict = field(default_factory=dict)
    tags: tuple = ()
    # 哪些旧的状态值在这次反馈后失去当前效力。历史原文仍保留。
    clear: tuple = ()
    when: str = "事发期间"


class Gallery:
    parallel_reads = True
    title = "东厅失踪的展品"
    goal = "判断取走者和取走时间，检验林是否来得及。给出身份和时间的独立依据。"
    hypotheses = ["林取走", "周取走", "其他人或身份不明"]

    def __init__(self, lag=6):
        self.lag = lag

    def start(self):
        return Reply("标准时间20:12林在大堂，大堂到东厅最快8分钟。展品已不在原处。",
                     {"lobby": 12, "walk": 8}, ("林", "东厅", "时间"))

    def actions(self, f):
        jobs = [
            Action("witness", "目击者", "取走展品时你看到了什么？如何确定时间？", ("东厅","时间"), 9),
            Action("dinner", "服务员", "晚餐为什么有人说开晚了？", ("晚餐",), 6),
            Action("desk", "登记处", "谁到过展厅，有什么可核对的身份记录？", ("身份", "林"), 7),
            Action("menu", "菜单", "晚餐供应了什么？", ("晚餐",), 1),
        ]
        if "display" in f:
            jobs += [Action("clock", "校时档案", "取走时挂钟与标准时间相差多少？", ("挂钟","时间"), 7),
                     Action("film", "展柜影像", "能从取走瞬间的画面辨认什么？", ("东厅","身份"), 8)]
        if "frame" in f and "roster" in f:
            jobs.append(Action("identity", "复核员", "画面里的编号能唯一对应到谁？核对本人和借用情况。", ("身份","编号"), 10))
        if "lag" in f:
            jobs.append(Action("validate", "独立记录仪", "独立记录的取走时间是多少？", ("时间","东厅"), 9))
        return jobs

    def perform(self, action, question):
        lag = self.lag
        return {
            "witness": Reply("取走时东厅挂钟指着20:16，我看不清脸。", {"display":16}, ("挂钟","东厅","时间")),
            "dinner": Reply("菜没晚。客人说东厅挂钟慢了六分钟。", {"rumor":6}, ("挂钟","晚餐")),
            "desk": Reply("登记簿记载林和周均曾到场。访客有编号，但仅凭登记无法证明是谁拿的。",
                          {"roster":True}, ("编号","林","周","身份")),
            "menu": Reply("主菜是南瓜汤。", {}, ("晚餐",)),
            "clock": Reply(f"事发时，标准时间减挂钟读数为 {lag:+d} 分钟，此段未调钟。",
                           {"lag":lag}, ("挂钟","校准","时间")),
            "film": Reply("取走者佩戴17号牌，影像连续，可见面部。", {"frame":17}, ("身份","编号")),
            "identity": Reply("将连续影像与登记照独立复核，画面中佩戴17号牌的是周本人。",
                              {"person":"周","matched":17}, ("编号","周","身份")),
            "validate": Reply(f"独立记录仪以标准时间记下展品脱离底座的时刻 20:{16+lag:02d}。",
                              {"timecheck":16+lag}, ("时间",)),
        }[action.key]

    def reason(self, f):
        # 领域约束只读取已查到的记录。支持字段会变成可追溯的证据编号。
        claims = []
        if "display" in f and "lag" not in f:
            claims.append(("钟差未核实，不能按挂钟读数直接排除林。", ["display"]))
        if "rumor" in f and "lag" in f and f["rumor"] != f["lag"]:
            claims.append(("服务员转述的钟差与校时档案冲突，采用档案并要求独立复核。", ["rumor","lag"]))
        timing = ["display","lag","lobby","walk"]
        if all(k in f for k in timing):
            t = f["display"] + f["lag"]
            possible = t >= f["lobby"] + f["walk"]
            result = "林在时间上也能到场，身份结论来自影像复核" if possible else "林来不及亲自取走"
            claims.append((f"按校时记录推算为20:{t:02d}。{result}。",timing))
        identity = ["frame","roster","matched","person"]
        if all(k in f for k in identity) and f["frame"] == f["matched"]:
            claims.append((f"影像、登记和本人复核指向{f['person']}。", identity))
        proof = timing + identity + ["timecheck"]
        missing = [k for k in proof if k not in f]
        answer = None
        if not missing:
            if f["timecheck"] != t or f["frame"] != f["matched"] or (not possible and f["person"]=="林"):
                missing = ["关键证据不一致，需重新核对"]
            else:
                answer = f"{f['person']}在标准时间20:{t:02d}取走展品。{result}。"
        return claims, answer, proof, missing


class Queue:
    parallel_reads = True
    title = "消失的排队时间"
    goal = "找出是哪一段造成延迟，并分别核实恢复状态与原始原因。"
    hypotheses = ["上游变慢", "队列暂停", "显示延迟"]

    def start(self):
        self.resumed = False
        return Reply("09:00 仿真工单系统，当前积压12件，用户报告处理很慢。",
                     {"backlog":12}, ("队列","积压"), when="09:00")

    def actions(self, f):
        a = [Action("upstream","上游计时","事发时上游耗时是否正常？",("上游","计时"),7),
             Action("queue","队列快照","核实事发时是否暂停并保留快照。",("队列",),9),
             Action("client","客户端","用户实际等待了多久？",("计时",),6)]
        if "paused_then" in f and not self.resumed:
            a.append(Action("resume","仿真队列","在隔离仿真里恢复处理，观察状态变化。",("队列",),10,2,True))
        if self.resumed:
            a.append(Action("after","独立计数器","恢复后是否有实际完成记录？",("队列","计时"),10))
        return a

    def perform(self, action, question):
        if action.key == "resume":
            self.resumed = True
            return Reply("09:04 已在仿真环境恢复消费，旧积压值失去时效。",{"resumed":True},("队列",),
                         ("backlog","paused_now"),"09:04")
        return {
            "queue": Reply("09:00快照显示消费暂停，工单均在等待消费。",{"paused_then":True,"paused_now":True},("队列",),when="09:00"),
            "client": Reply("同一工单实际等待120秒，其中119秒等在队列。",{"wait":119},("计时","队列"),when="09:00"),
            "upstream": Reply("同一工单上游耗时1秒，符合平日水平。",{"up":1},("上游","计时"),when="09:00"),
            "after": Reply("09:06独立计数器确认原12件全部完成，当前积压0件。",
                           {"backlog":0,"finished":12},("队列",),when="09:06")
        }[action.key]

    def reason(self, f):
        c = []
        if "backlog" in f:
            c.append((f"最近一次有效积压观测为{f['backlog']}件。", ["backlog"]))
        if f.get("paused_now"):
            c.append(("当前快照显示暂停。",["paused_now"]))
        if f.get("paused_then") and "wait" in f:
            c.append(("暂停快照与客户端等待记录共同支持队列环节延迟。",["paused_then","wait"]))
        proof = ["wait","up","paused_then","resumed","finished","backlog"]
        missing = [k for k in proof if k not in f]
        answer = None
        if not missing:
            if f["wait"] > f["up"] and f["paused_then"] and f["resumed"] and f["finished"] == 12 and f["backlog"] == 0:
                answer = "直接延迟来自消费暂停，120秒中119秒在排队。原12件已处理完。暂停的更早原因仍未知。"
            else:
                missing = ["历史与恢复记录不支持预期解释"]
        return c, answer, proof, missing

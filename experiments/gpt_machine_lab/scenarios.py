"""公开模型与私有仿真参数分开存放。模型没有每案固定的答案表。"""
from pathlib import Path
import json


def build(title,goal,branches,aliases):
    nodes=[]
    terminal=[]
    for j,(area,mid,causes) in enumerate(branches):
        roots=[]
        for i,label in enumerate(causes):
            key=f"cause{j}_{i}"
            nodes.append(dict(id=key,label=label,area=area,cost=1+i%2))
            roots.append(key)
        k=f"stage{j}"
        nodes.append(dict(id=k,label=mid,parents=roots,area=area))
        terminal.append(k)
    # 两层汇聚产生可能共享下游的竞争解释。
    for i in (0,1):
        nodes.append(dict(id=f"group{i}",label=aliases[i],area="汇聚",parents=terminal[i::2]))
    nodes.append(dict(id="symptom",label=goal,area="用户体验",parents=["group0","group1"]))
    return dict(title=title,goal="symptom",nodes=nodes,max_faults=2)


SERVER=build("机器 A · 批处理突然超时","端到端工单延迟超过本机基线",[
    ("处理器","计算排队",["批量转换任务争用计算时间","并行编译进程过多","虚拟机计算配额下降"]),
    ("内存","工作集反复换入",["缓存长期未回收","批次数据超过内存容量","常驻作业占用增加"]),
    ("磁盘","写入等待增加",["归档压缩争用磁盘","日志刷新过于频繁","快照任务与写入重叠"]),
    ("调度","任务等待执行",["消费线程暂停","执行池并发上限降低","定时作业集中启动"]),
    ("数据","输入预处理变慢",["输入记录重复","解码回退到慢路径","批量校验积压"]),
    ("应用","应用请求等待",["应用内部锁竞争","工作进程初始化变慢","应用重试间隔过长"]),
],["处理链耗时过高","等待链耗时过高"])

LINE=build("机器 B · 分拣台交付节拍下降","交付延期",[
    ("进料","进料等待",["托盘补给间隔变长","物料尺寸不匹配"]),
    ("称量","称重环节超时",["秤读数持续波动","重复称重次数增加"]),
    ("贴标","贴标处理时间增长",["标签批次间隔过长","标签队列重复入队"]),
    ("转运","转运等待",["周转箱未及时返回","班次交接期间积压"]),
],["准备段滞后","流转段滞后"])

LIVE=dict(title="本机 · 当前资源压力快照",goal="pressure",max_faults=3,nodes=[
    dict(id="cpu",area="CPU",label="CPU 采样占用达到 90%"),
    dict(id="ram",area="内存",label="内存占用达到 90%"),
    dict(id="disk",area="系统卷",label="系统卷空间占用达到 95%"),
    dict(id="pressure",area="汇总",label="至少一项资源达到示例阈值",parents=["cpu","ram","disk"])
])


def save(path,value):
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf8")


if __name__=="__main__":
    path=Path("data")
    path.mkdir(exist_ok=True)
    for name,spec,truth in [
        ("server",SERVER,dict(roots=["cause1_1","cause2_0"],flip=["stage1:1"],lost=["stage2:1"])),
        ("line",LINE,dict(roots=["cause0_1","cause3_0"],flip=["group1:1"],lost=[]))]:
        save(path/(name+".json"),spec)
        save(path/(name+".sealed.json"),truth)

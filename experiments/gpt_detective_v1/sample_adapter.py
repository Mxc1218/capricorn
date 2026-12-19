"""自由提问模式的全自动联调示例。用虚构口供代替手工输入，不含答案或结论判定。"""
from pathlib import Path
from cases import Reply
from open_case import load_case


def create():
    env = load_case(Path(__file__).with_name("my_case.json"))

    def perform(action, question):
        # 接赛方时，将下面的固定回复换成正式 SDK 的一次调用。
        replies = {
            "目击者":"展品被取走时我看的是东厅挂钟，显示20:16，没有看清脸。",
            "服务员":"客人以为晚餐开迟了，后来才发现东厅挂钟慢了。",
            "校时负责人":"当晚东厅挂钟一直慢6分钟，挂钟20:16时标准时间为20:22。"
        }
        return Reply(replies[action.subject],tags=action.tags)
    env.perform = perform
    return env

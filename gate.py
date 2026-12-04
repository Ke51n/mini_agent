"""审批闸门：工具分四类——写、交互、MCP、读；只有写和 MCP 要人点一次头，批过本会话同类全放行。

交互工具（clarify / delegate_task）和读工具不问。
谁来答：终端直接 input()；微信由 weixin 挂上 ASK（发一条消息，这个号的下一条原文就是答复，
审批按 YES 判真假，clarify 原样收下）。
子代理和定时任务不到这里——它们的工具表里只剩读工具（见 registry.READONLY）。
开关在 conf/config.yaml 的 approval 段：mode 管问不问，noninteractive 管没人能答的入口放不放。
"""

import sys

from . import config
from .ui import tool as tool_label, tty

KINDS: dict[str, str] = {  # 每个要审批的工具一行；没列的都算 read，mcp_ 前缀算 mcp
    "write_file": "write", "patch": "write", "skill_manage": "write",
    "shell": "write", "execute_code": "write", "cronjob": "write",
    "persona": "write", "todo": "write",  # 都直接写 conf/ 下的文件，跟 skill_manage 同理
    "clarify": "human", "delegate_task": "human",  # human = 要活人接话：问人、派活
}
APPROVE: dict[str, str] = {"write": "写工具", "mcp": "MCP 工具"}  # 要人点头的两类 → 问人时的叫法；交互和读不列就不问
_yes: set[str] = set()  # 本会话已批的类别
_no: set[str] = set()  # 用户明确拒绝过的类别：本会话不再问
YES = {"y", "yes", "是", "好", "行", "批准", "允许"}  # 终端和微信共用这一套肯定词
ASK = None  # 没人守终端时的提问器（微信挂进来）：ask(q, tag) -> 这个号回的原文，None 表示没答；一直为 None 就只剩终端这一路


def kind_of(name: str) -> str:
    """四类里的哪一类：write 动盘/动进程、human 要活人接话、mcp 外部工具（按前缀）、read 其余。"""
    return "mcp" if name.startswith("mcp_") else KINDS.get(name, "read")


def _no_asker(name: str, label: str) -> str:
    return f"ERROR 当前入口没人能审批：{name} 属 {label}，要用户在终端里点头才能做"


def _terminal(q: str, _tag: str = "审批") -> str | None:
    """终端里问一句；读到 EOF（管道、关掉的 stdin）就是没答。_tag 只为和 ASK 同签名。"""
    print(f"\n{q} ", end="", flush=True, file=sys.stderr)
    try:
        return input()
    except (EOFError, OSError):
        print(file=sys.stderr)
        return None


def clear() -> None:
    """新会话开头调（chat 的 /new、微信换个号）：上一会话批过、拒过的都不算。"""
    _yes.clear()
    _no.clear()


def check(name: str, args: dict | None = None) -> str | None:
    """问一次；None = 放行，返回文本 = 拒绝（原样回给模型）。"""

    kind = kind_of(name)
    if kind not in APPROVE or kind in _yes:  # read 和 human 不问
        return None
    label = APPROVE[kind]
    if kind in _no:
        return f"ERROR 用户本会话拒绝过 {label}，别再试；只做只读的活或把情况告诉用户"
    mode = config.get("approval.mode")
    if mode == "deny":
        return f"ERROR approval.mode = deny，{label}一律拒绝"
    ask = ASK or (_terminal if tty() else None)  # 微信先挂 ASK；终端只看 stdin 是不是 tty（管道接走的 chat 会把下一行输入当成答案吃掉）
    if mode == "allow" or (ask is None and config.get("approval.noninteractive") == "allow"):
        _yes.add(kind)
        return None
    if ask is None:
        return _no_asker(name, label)
    shown = tool_label(name, args or {})  # 和 [tool] 行同一套人话参数：压平换行、截断加省略号，代码原文不进审批提示
    ans = ask(f"⚠ 本会话第一次 {label}: {shown}\n放行后同类工具都不再问。要放行吗?（y 允许 / n 拒绝）", "审批")
    if ans is None:  # 没答（终端读到 EOF）：不记拒绝，下一轮还能再问
        return _no_asker(name, label)
    if ans.strip().lower() in YES:
        _yes.add(kind)
        return None
    _no.add(kind)
    return f"ERROR 用户拒绝了 {label}，本会话不再问；只做只读的活或把情况告诉用户"

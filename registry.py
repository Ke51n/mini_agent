"""工具注册表：一个装饰器 + 一个分发器。名字、描述、JSON Schema 全从签名推导。"""

import inspect, json
from typing import get_args, get_origin, get_type_hints

from . import gate
from .ui import clip

_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}
_CONV = {"boolean": lambda v: v.strip().lower() in {"1", "true", "yes", "y", "是"}, "integer": lambda v: int(float(v)), "number": float, "array": json.loads, "object": json.loads}
READONLY = False  # 定时任务与子代理：没人能审批，只有读工具进 tools[]，写/交互/MCP 干脆不给，不是拦在后面
_FUNCS: dict[str, object] = {}
_SPECS: dict[str, dict] = {}
_BLOCKED: dict[str, str] = {}  # 工具被摘掉时回的那句，没定制的用 READONLY_MSG；分类本身在 gate.KINDS
READONLY_MSG = "ERROR 当前入口（定时任务 / 子代理）只有读工具：写、交互、MCP 三类都摘掉了，把结论写回回答里，交给主会话去动手"


def tool(name: str, desc: str, blocked: str | None = None):
    """登记成模型可调用的工具；blocked 是这个工具在只读入口被硬调时回的那句，不填给通用文案。"""

    def register(fn):
        if blocked:
            _BLOCKED[name] = blocked
        _FUNCS[name] = fn
        _SPECS[name] = {"type": "function", "function": {"name": name, "description": desc, "parameters": _schema(fn)}}
        return fn

    return register


def _json_type(hint) -> str:
    """Python 注解 → JSON Schema 类型；Optional[X] / X|None 取 X。"""
    origin = get_origin(hint)

    if origin in (list, dict):
        return _TYPES[origin]
    args = [a for a in get_args(hint) if a is not type(None)]
    return _json_type(args[0]) if args else _TYPES.get(hint, "string")


def _schema(fn) -> dict:
    hints = get_type_hints(fn)
    props, required = {}, []

    for p in inspect.signature(fn).parameters.values():
        props[p.name] = {"type": _json_type(hints.get(p.name, str))}
        if p.default is inspect.Parameter.empty:
            required.append(p.name)
    return {"type": "object", "properties": props, "required": required}


def _visible(name: str) -> bool:
    if READONLY and gate.kind_of(name) != "read":  # 写/交互/MCP：没人接话的入口只发读工具
        return False
    return True


def specs() -> list[dict]:
    return [s for n, s in _SPECS.items() if _visible(n)]


def funcs() -> dict[str, object]:
    return {n: f for n, f in _FUNCS.items() if _visible(n)}


def raw(name: str, desc: str, params: dict, fn) -> bool:
    """外部工具（MCP）：schema 由对方给，不推导；重名返回 False。"""

    if name in _FUNCS:
        return False
    _FUNCS[name] = fn
    _SPECS[name] = {"type": "function", "function": {"name": name, "description": desc, "parameters": params}}
    return True


def _coerce(prop, value):
    """按 schema 把参数纠一次型：模型常把 20、false、["a"] 都写成字符串。"""
    kind = prop.get("type", "")

    if not isinstance(value, str) or kind not in _CONV:
        return value
    try:
        return _CONV[kind](value)
    except ValueError:  # 不是 JSON 的字符串原样交给工具：让它报「goals 要是数组」，别拿 JSONDecodeError 挡住模型
        return value


def call(name: str, args: dict | None) -> str:
    """工具出口：纠型、闸门、调用、出错——任何异常都变成一行 ERROR 文本回给模型。"""

    try:
        fn = _FUNCS.get(name)

        if fn is None:
            return f"ERROR 未知工具 {name}，可用: {', '.join(n for n in _FUNCS if _visible(n))}"
        if not _visible(name):  # 模型自己翻到了被摘掉的工具：回一句为什么没有，别当未知工具
            return _BLOCKED.get(name, READONLY_MSG)
        props = _SPECS[name]["function"]["parameters"].get("properties") or {}  # MCP 的无参工具常只给 {"type":"object"}
        mcp = gate.kind_of(name) == "mcp"
        if not mcp:
            unknown = sorted(k for k in (args or {}) if k not in props)  # 参数名写错不能默默丢掉：否则模型以为筛过了
            if unknown:
                return f"ERROR 未知参数 {', '.join(unknown)}；可用: {', '.join(props) or '无'}"
        kwargs = {k: _coerce(props[k], v) if k in props else v for k, v in (args or {}).items()}  # MCP 没声明 properties 的照原样传：丢了参数它只会答错
        need = _SPECS[name]["function"]["parameters"].get("required") or []
        if missing := [k for k in need if k not in kwargs]:  # 交给 fn(**kwargs) 只会抛 TypeError，模型看不出缺的是哪个
            return f"ERROR 缺参数 {', '.join(missing)}；可用: {', '.join(props) or '无'}"
        if refused := gate.check(name, kwargs):
            return refused
        out = fn(**kwargs)
        return clip("" if out is None else str(out))
    except Exception as e:
        return f"ERROR {type(e).__name__}: {e}"

"""一个进程一个 OpenAI 兼容客户端：建一次、调一次，返回 assistant 消息。

工具表从 registry 取。请求失败不抛，把错误原文当成模型的话返回（开头是 [API 失败]、带 failed），
main 靠前缀决定退出码，loop 靠 failed 把这步换成一行占位收尾、让历史不断在工具结果上——调用方只认一种返回形状，不用写分支。
"""

import json

from openai import NOT_GIVEN, OpenAI

from . import config
from .registry import specs

client = None  # setup() 建的客户端，一个进程只建一次
model = ""  # 当前模型名：拼 system prompt、写会话 meta 都用它


def setup() -> tuple[str, str]:
    """读 model 段建客户端，返回 (base_url, 模型名) 给启动横幅；密钥只在这里取一次。"""
    global client, model
    m = config.load()["model"]
    client = OpenAI(base_url=m["base_url"], api_key=m["api_key"], timeout=m["timeout"], max_retries=2)  # 5xx、断线由 SDK 退避重试两次
    model = m["default"]
    return m["base_url"], model


def _fail(text) -> dict:
    """失败也走同一种消息形状：main 看 [API 失败] 前缀定退出码，loop 看 failed 换成占位行。"""
    return {"role": "assistant", "content": f"[API 失败] {text}", "tool_calls": None, "usage": {"in": 0, "out": 0}, "failed": True}


def _text(content) -> str:
    """正文落成字符串：None 归空串，分段数组拼起来，其余（str/对象）原样。"""
    if content is None:
        return ""
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content)


def _args_text(args) -> str:
    """工具入参统一成 JSON 字符串：有的服务直接给对象，loop 只按字符串解析。"""
    return json.dumps(args, ensure_ascii=False) if isinstance(args, (dict, list)) else (args or "")


def _usage(u) -> dict:
    """usage 缺字段时记 0：有的兼容服务给 {} 或 null，None 进了算账就崩。"""
    return {"in": getattr(u, "prompt_tokens", 0) or 0, "out": getattr(u, "completion_tokens", 0) or 0} if u else {"in": 0, "out": 0}


def chat(messages: list[dict], use_tools: bool = False) -> dict:
    """发一次请求，返回 assistant 消息：content、tool_calls、usage{in, out}。

    失败时 content 是 "[API 失败] 原文"、usage 记 0、failed 为 True，形状和正常回答一样。
    """
    try:
        r = client.chat.completions.create(model=model, messages=messages, temperature=config.get("model.temperature"), tools=specs() if use_tools else NOT_GIVEN)
        if not hasattr(r, "choices"):  # 200 却不是 chat.completion：代理的错误页、指错的端点
            return _fail(f"响应不是 chat.completion：{str(r)[:200]}")
        if not r.choices:  # 兼容服务出错时会回一条空响应
            return _fail("空响应")
        m = r.choices[0].message
        content = _text(m.content)
        calls = [{"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": _args_text(c.function.arguments)}} for c in m.tool_calls or []]
    except Exception as e:  # 状态码、超时、断线、200 却不是 JSON 都在这收口：抛出去会把整轮对话崩成 traceback
        return _fail(e)
    if not content and not calls:
        return _fail("空响应")
    return {"role": "assistant", "content": content, "tool_calls": calls or None, "usage": _usage(getattr(r, "usage", None))}

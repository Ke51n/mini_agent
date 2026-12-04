"""文件工具：读（文本 / pdf / office）、整写、定点 patch、正则搜索。"""

import json, re, zipfile
from itertools import islice
from pathlib import Path

from .. import config
from ..registry import tool

_TAGS = re.compile(r"<[^>]+>")  # 抽 xml 正文用：把标签全削掉
SKIP = {".git", ".venv", "__pycache__", config.OUT.name}  # out/ 是工具超长结果的落盘副本，搜它只是复读
SCAN_MAX = 5000  # 一次搜索最多走多少个文件：包外可能是整个盘，别再往下爬


def _redos(p: str) -> bool:
    """组里带量词、组外再套量词 = 指数级回溯；Python re 没有超时，匹配前直接挡掉。"""

    body, i, n = [False], 0, len(p)  # body[-1]：当前这层组体里出现过量词

    while i < n:
        c = p[i]

        if c == "\\":  # 转义的下一个字符是字面量，\( 不是组
            i += 2
        elif c == "[":
            j = p.find("]", i)
            i = n if j < 0 else j + 1
        elif c == "(":
            body.append(False)
            i += 1
        elif c == ")":
            i += 1
            hit = body.pop() if len(body) > 1 else False
            nxt = p[i:i + 1]

            brace = p[i:p.find("}", i) + 1] if nxt == "{" else ""
            if hit and (nxt in ("+", "*") or "," in brace):  # (x){2} 定长不回溯，(x){2,} 才回溯
                return True
            body[-1] |= hit  # 组里套的组已经危险，外层再套量词一样危险
        else:
            j = p.find("}", i)
            if c in "+*" or (c == "{" and "," in p[i:(n if j < 0 else j + 1)]):
                body[-1] = True
            i += 1
    return False


def _path(path: str) -> Path:
    """路径不设边界：绝对路径、~ 照用，相对路径按工作根。读写都能出到包外——写盘那道关是审批闸门，不是这里。"""
    p = Path(path).expanduser()
    return p if p.is_absolute() else config.ROOT / p


def _rel(p: Path) -> str:
    """命中路径能相对工作根就相对，根外给绝对路径。"""
    try:
        return str(p.relative_to(config.ROOT))
    except ValueError:
        return str(p)


def _office(p: Path) -> str:
    """xlsx 交给 openpyxl；docx/pptx 直接按 zip 读 xml 抽正文。"""

    if p.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook  # 按需导入：没装 openpyxl 也不该挡住整个包

        wb = load_workbook(p, read_only=True, data_only=True)
        try:
            sheets = wb.worksheets
            # 提醒放开头：放结尾的大表会被 ui.clip 截掉，模型就不知道还有 sheet 没读
            out = [f"（共 {len(sheets)} 个 sheet，只读了前 3 个）"] if len(sheets) > 3 else []
            for ws in sheets[:3]:
                out.append(f"== {ws.title}")
                for row in ws.iter_rows(values_only=True):
                    if any(v is not None for v in row):
                        out.append(" | ".join("" if v is None else str(v) for v in row))
        finally:  # read_only 会把 zip 句柄一直攥着，不关就在 Windows 上锁着这个文件
            wb.close()
        return "\n".join(out)

    with zipfile.ZipFile(p) as z:
        if p.suffix.lower() == ".docx":
            return _TAGS.sub("", z.read("word/document.xml").decode("utf-8", "ignore").replace("</w:p>", "\n")).strip()
        names = z.namelist()
        keep, out = config.get("limits.slide_chars"), []
        # 按页码数字排，别按字典序：slide10 会排在 slide2 前面
        for i, n in enumerate(sorted((n for n in names if n.startswith("ppt/slides/slide")), key=lambda n: int(re.findall(r"\d+", n)[-1])), 1):
            txt = _TAGS.sub(" ", z.read(n).decode("utf-8", "ignore")).strip()
            cut = "" if len(txt) <= keep else f" …（本页共 {len(txt)} 字符，只留前 {keep}）"
            out.append(f"-- slide {i}: " + txt[:keep] + cut)
        return "\n".join(out)


def _syntax(p: Path, content: str) -> str:
    """写完顺手查语法，错误直接回给模型。"""

    try:
        if p.suffix == ".py":
            compile(content, str(p), "exec")
        elif p.suffix == ".json":
            json.loads(content)
    except SyntaxError as e:
        return f" ⚠语法错误 第{e.lineno}行: {e.msg}"
    except json.JSONDecodeError as e:
        return f" ⚠JSON错误: {e}"
    return ""


@tool("read_file", "读文件：文本带行号可翻页；docx/xlsx/pptx 直接抽正文；pdf 抽文本；可读任意路径（绝对、~、包外都行）")
def read_file(path: str, offset: int = 1, limit: int | None = None) -> str:
    p = _path(path)

    if not p.exists():
        return f"ERROR 不存在: {path}"

    if p.is_dir():
        return f"ERROR {path} 是目录（search_files 可列内容）"

    ext = p.suffix.lower()

    if ext in (".docx", ".xlsx", ".pptx"):
        return _office(p)

    if ext == ".pdf":
        from pypdf import PdfReader  # 按需导入：没装 pypdf 也能读其它文件

        lines = "\n".join(page.extract_text() or "" for page in PdfReader(str(p)).pages).splitlines()
    else:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(offset, 1) - 1

    if not lines:  # 空文件：说 offset 超了会让人以为文件里有东西没读到
        return "[空文件]"
    if start >= len(lines):
        return f"[共 {len(lines)} 行，offset={offset} 超了]"
    # 按字符预算算行数：交给 ui.clip 去截，尾部那句「接着读 offset=」会先被截掉，模型就以为读完了
    budget = config.get("limits.tool_result_chars") - 200
    want = max(1, limit) if limit is not None else config.get("limits.read_file_lines")  # limit=0 会给出「本次 5-4 行」这种空段
    rows, used = [], 0

    for i, s in enumerate(lines[start:start + want], start + 1):
        row = f"{i}|{s}"

        if rows and used + len(row) + 1 > budget:
            break
        rows.append(row)
        used += len(row) + 1
    last = start + len(rows)
    tail = f"[共 {len(lines)} 行，本次 {start + 1}-{last} 行，接着读 offset={last + 1}]" if last < len(lines) else f"[共 {len(lines)} 行，已到末尾]"
    return "\n".join(rows + [tail])


@tool("write_file", "整份覆盖写文件（可写包外），写完自动查语法（py/json）")
def write_file(path: str, content: str) -> str:
    p = _path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8", newline="\n")  # Windows 默认会把 \n 翻成 \r\n
    return f"OK {path} {len(content.encode())}B{_syntax(p, content)}"


@tool("patch", "定点替换唯一原文；old_string 必须逐字命中，命中多处要加长或 replace_all")
def patch(path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
    p = _path(path)

    if not p.exists():
        return f"ERROR 不存在: {path}"

    if not old_string:  # s.count("") 是 len+1，replace("") 会在每个字符间插入 new
        return "ERROR old_string 不能为空"
    s = p.read_text(encoding="utf-8")
    n = s.count(old_string)

    if not n:
        return "ERROR matched=0（old_string 未找到，先 read_file 确认原文）"

    if n > 1 and not replace_all:
        return f"ERROR matched={n}（不唯一，加长上下文或 replace_all=true）"
    out = s.replace(old_string, new_string)
    nl = "\r\n" if b"\r\n" in p.read_bytes() else "\n"  # 原文件是 CRLF 就照原样写回，别顺手把整份换行翻掉
    p.write_text(out, encoding="utf-8", newline=nl)
    return f"OK replaced={n if replace_all else 1}{_syntax(p, out)}"


def _scan(f: Path, rx, context: int, width: int) -> list[str]:
    """一个文件里的命中块：命中行用 `:`、上下文行用 `-` 打头，按文件原序排。"""
    lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
    out = []

    for i, s in enumerate(lines):
        if not rx.search(s):
            continue
        lo, hi = max(0, i - context), min(len(lines), i + context + 1)
        out.append("\n".join(f"{j + 1}{':' if j == i else '-'}{lines[j].rstrip()[:width]}" for j in range(lo, hi)))
    return out


@tool("search_files", "正则搜内容，可给 glob/context/limit/output_mode(content|files_only|count)；path 可以是包外目录")
def search_files(pattern: str, path: str = ".", glob: str | None = None, context: int = 0, limit: int | None = None, output_mode: str = "content") -> str:
    if _redos(pattern):
        return "ERROR 嵌套量词（如 (a+)+）会指数级回溯挂住会话，改成 (ab)+ 或 [^x]+ 这种不嵌套的写法"
    try:
        rx = re.compile(pattern)
    except re.error as e:  # 正则不合法是模型写错了，得让它看见哪错，别让 registry 包成「ERROR error: ...」
        return f"ERROR 正则不合法：{e}"

    if output_mode not in ("content", "files_only", "count"):
        return f"ERROR output_mode={output_mode}（content/files_only/count）"
    limit = limit if limit is not None else config.get("limits.search_limit")
    width = config.get("limits.search_line_chars")
    kb = config.get("limits.search_max_file_kb") * 1024
    base = _path(path)

    if not base.exists():
        return f"ERROR 不存在: {path}"
    files = [base] if base.is_file() else sorted(islice(base.rglob(glob or "*"), SCAN_MAX + 1))  # 惰性取：包外可能是整个盘，别一次走完
    capped = len(files) > SCAN_MAX
    files = files[:SCAN_MAX]
    hits, brief = [], []

    for f in files:
        if not f.is_file() or any(x in f.parts for x in SKIP) or f.stat().st_size > kb:  # 跳过目录、版本库/虚拟环境/缓存、超大文件（kb 是字节上限）
            continue
        rows = _scan(f, rx, context, width)

        if not rows:
            continue

        if output_mode == "files_only":
            brief.append(_rel(f))
        elif output_mode == "count":
            brief.append(f"{_rel(f)}:{len(rows)}")
        else:
            hits += [f"{_rel(f)}:{r}" for r in rows]

            if len(hits) >= limit:  # content 模式边扫边停，不必读完全部文件
                return "\n".join(hits[:limit]) + f"\n[命中上限 {limit}]"

    out = hits if output_mode == "content" else brief[:limit]  # 另两种模式每个文件只占一行，同样按 limit 截
    if capped:
        out = out + [f"[只扫了前 {SCAN_MAX} 个文件]"]
    return "\n".join(out) or "(无匹配)"

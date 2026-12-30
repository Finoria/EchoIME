"""Explicit local exports only. Never search chat databases or raw session folders."""

import json
import re
import stat
from collections import Counter
from pathlib import Path

from extract import Document, Reader, analyze, digest, file_id, linked
from sensitive import EMPTY_LABEL, detection_text
from sensitive import MESSAGE as SENSITIVE

MAX = 32 * 1024 * 1024
HEADER = re.compile(
    r"^(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}\s+)?\d{1,2}:\d{2}(?::\d{2})?\s+(.{1,100}?)\s*[\(（<](\d{4,16})[\)）>]\s*$"
)


def qq_message(row):
    """Accept only unambiguous IDs and plain text. Skip forwarded and quoted segments."""
    if not isinstance(row, dict) or row.get("type", "text") not in ("text", "message"):
        return None
    if row.get("post_type", "message") != "message":
        return None
    nested = row.get("sender", {})
    if isinstance(nested, str):
        # Some exports put the display name here. Never use it as an ID.
        nested = {}
    if not isinstance(nested, dict):
        return None
    ids = [
        str(obj[key])
        for obj, key in ((row, "sender_id"), (row, "user_id"), (nested, "user_id"))
        if key in obj
    ]
    if not ids or len(set(ids)) != 1 or not re.fullmatch(r"[0-9]{4,16}", ids[0]):
        return None
    body = row.get("message")
    if isinstance(body, list):
        parts = []
        for item in body:
            if not isinstance(item, dict) or item.get("type") != "text":
                continue
            data = item.get("data", {})
            if isinstance(data, dict) and isinstance(data.get("text"), str):
                parts.append(data["text"])
        msg = "\n".join(parts)
    elif body is None or isinstance(body, str):
        msg = row.get("text", row.get("raw_message", body))
    else:
        return None
    if not isinstance(msg, str) or not msg.strip():
        return None
    return ids[0], msg


def qq_rows(text, me, jsonl=False):
    if not me or not re.fullmatch(r"[0-9]{4,16}", me):
        raise ValueError("请填写自己的 QQ 号码")
    if jsonl or text.lstrip().startswith(("{", "[")):
        if jsonl:
            items = (json.loads(line) for line in text.splitlines() if line.strip())
        else:
            data = json.loads(text)
            items = data.get("messages", [data]) if isinstance(data, dict) else data
        for row in items:
            parsed = qq_message(row)
            if parsed:
                sender, msg = parsed
                yield sender == me, msg
        return
    sender = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = HEADER.fullmatch(line)
        if m:
            sender = m[2]
            continue
        # Only the first body line after a definite header is attributable.
        if sender and not re.match(r"^\d{1,4}[-:/]", line):
            yield sender == me, line
        sender = None


def conversation_nodes(record):
    """Only the selected edit path can contribute text or repetition counts."""
    nodes = record["mapping"]
    error = "会话分支不完整或无法确定当前版本，请重新导出"
    if "current_node" in record:
        key = record["current_node"]
    else:
        linked_nodes = [
            n
            for n in nodes.values()
            if isinstance(n, dict) and ("parent" in n or "children" in n)
        ]
        if not linked_nodes:
            return nodes.values()  # Legacy flat exports.
        parents = {
            n["parent"] for n in linked_nodes if isinstance(n.get("parent"), str)
        }
        leaves = nodes.keys() - parents
        if len(leaves) != 1:
            raise ValueError(error)
        key = leaves.pop()

    chain = []
    seen = set()
    while True:
        if not isinstance(key, str) or not key or key in seen:
            raise ValueError(error)
        node = nodes.get(key)
        if not isinstance(node, dict) or "parent" not in node:
            raise ValueError(error)
        seen.add(key)
        chain.append(node)
        key = node["parent"]
        if key is None:
            break
    if "current_node" not in record and len(chain) != len(nodes):
        raise ValueError(error)
    return reversed(chain)


def messages(record):
    if not isinstance(record, dict):
        return
    if record.get("type") in (
        "tool_result",
        "tool_call",
        "function_call_output",
        "response_item",
    ):
        return
    if "mapping" in record and isinstance(record["mapping"], dict):
        for node in conversation_nodes(record):
            if isinstance(node, dict):
                yield from messages(node.get("message"))
    elif "messages" in record and isinstance(record["messages"], list):
        for msg in record["messages"]:
            yield from messages(msg)
    elif record.get("type") == "event_msg":
        payload = record.get("payload", {})
        if isinstance(payload, dict) and payload.get("type") == "user_message":
            yield payload.get("message", "")
    elif "author" in record and not isinstance(record["author"], dict):
        return
    elif {
        role
        for role in (record.get("role"), (record.get("author") or {}).get("role"))
        if role is not None
    } == {"user"}:
        metadata = record.get("metadata")
        if isinstance(metadata, dict) and metadata.get(
            "is_visually_hidden_from_conversation"
        ):
            return
        body = record.get("content")
        if isinstance(body, str):
            yield body
        elif (
            isinstance(body, dict)
            and body.get("type") in ("text", "input_text")
            and isinstance(body.get("text"), str)
        ):
            yield body["text"]
        elif isinstance(body, dict) and body.get("content_type") in (
            "text",
            "multimodal_text",
        ):
            parts = body.get("parts", [])
            if isinstance(parts, list):
                yield "\n".join(x for x in parts if isinstance(x, str))
        elif isinstance(body, list):
            yield "\n".join(
                x["text"]
                for x in body
                if isinstance(x, dict)
                and x.get("type") in ("text", "input_text")
                and isinstance(x.get("text"), str)
            )


def agent_rows(text, jsonl):
    data = (
        (json.loads(line) for line in text.splitlines() if line.strip())
        if jsonl
        else json.loads(text)
    )
    if isinstance(data, dict):
        data = [data]
    for record in data:
        for line in messages(record):
            if isinstance(line, str) and not line.lstrip().startswith(
                ("<", "# AGENTS.md")
            ):
                yield True, line


def collect(rows):
    own = []
    report = Counter()
    previous = None
    pending_value = False
    for mine, msg in rows:
        if not mine:
            # No interlocutor text reaches the tokenizer or database.
            report["对方"] += 1
            previous = (
                "回应提问" if re.search("[?？]|吗$|么$", msg.strip()) else "接续回复"
            )
            continue
        report["本人"] += 1
        if previous:
            report[previous] += 1
        previous = None
        check = detection_text(msg) if len(msg) <= 8192 else ""
        if len(msg) > 8192 or pending_value or SENSITIVE.search(check):
            if check.strip():
                pending_value = bool(EMPTY_LABEL.search(check))
            report["过滤"] += 1
            continue
        clean = re.sub(r"\x60\x60\x60[\s\S]*?(?:\x60\x60\x60|$)", "", msg)
        own.extend(
            line
            for line in clean.splitlines()
            if not line.lstrip().startswith(("#", "<", "//", "[CQ:", "http", ">"))
        )
    if not report["本人"]:
        raise ValueError("没有匹配到本人消息，请检查格式或 QQ 号码")
    if not own:
        raise ValueError("没有可提取的本人文本")
    return "\n".join(own), report


def read_own(path, me, budget):
    if linked(path) or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("仅支持本地文件")
    with path.open("rb") as f:
        raw = f.read(MAX + 1)
    budget[0] += len(raw)
    if budget[0] > 96 * 1024 * 1024:
        raise OverflowError("总量超过 96 MiB")
    if len(raw) > MAX:
        raise ValueError("超过 32 MiB")
    try:
        text = raw.decode(
            "utf16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        )
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    rows = (
        qq_rows(text, me, path.suffix.lower() == ".jsonl")
        if me is not None
        else agent_rows(text, path.suffix.lower() == ".jsonl")
    )
    mine, report = collect(rows)
    if len(mine) > 500000:
        raise ValueError("本人消息超过 50 万字，请拆分")
    return mine, report


def batch(paths, me):
    if len(paths) > 100:
        raise ValueError("一次最多选择 100 份")
    reader = Reader()
    docs = []
    errors = []
    budget = [0]
    try:
        for path in dict.fromkeys(map(Path, paths)):
            try:
                mine, report = read_own(path, me, budget)
                _, terms = analyze(mine, reader)
                if not terms:
                    raise ValueError("没有可用的重复短语或专名")
                key = digest(("history:" + file_id(path)).encode())
                title = ("QQ" if me is not None else "Agent") + " · " + path.name[:95]
                d = Document(
                    key,
                    title,
                    digest(mine.encode()),
                    {"正文": report["本人"]},
                    [
                        (py, w, "", kind, n)
                        for py, w, role, kind, n in terms
                        if not role
                    ],
                )
                if not d.terms:
                    raise ValueError("没有可导入的词条")
                docs.append((d, report))
            except OverflowError:
                errors.append("总量超过 96 MiB，其余未读")
                break
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
                RecursionError,
            ) as e:
                reason = str(e) if type(e) is ValueError else "文件或格式不支持"
                errors.append(f"{path.name[:40]} · {reason[:60]}")
        return docs, errors
    finally:
        reader.close()

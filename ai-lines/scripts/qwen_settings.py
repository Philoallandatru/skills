"""Add the Qwen hook while retaining existing JSON and JSONC settings."""

import json
import re


STRING = r'"(?:\\.|[^"\\])*"'
COMMENTS = re.compile(STRING + r"|//[^\r\n]*|/\*[\s\S]*?\*/")
TRAILING = re.compile(STRING + r"|,(?=\s*[}\]])")
DECODER = json.JSONDecoder()


def json_view(source):
    """Mask JSONC syntax while keeping offsets into the original text."""
    stripped = COMMENTS.sub(
        lambda match: match[0] if match[0][0] == '"' else re.sub(r"[^\r\n]", " ", match[0]),
        source,
    )
    return TRAILING.sub(lambda match: " " if match[0] == "," else match[0], stripped)


def whitespace(view, offset):
    return offset + len(view[offset:]) - len(view[offset:].lstrip())


def member(view, offset, wanted):
    pos = whitespace(view, offset + 1)
    while view[pos] != "}":
        key, end = DECODER.raw_decode(view, pos)
        start = whitespace(view, whitespace(view, end) + 1)
        if key == wanted:
            return start
        _, end = DECODER.raw_decode(view, start)
        pos = whitespace(view, end) + 1
        if view[pos - 1] == "}":
            break
        pos = whitespace(view, pos)
    raise ValueError(f"找不到 Qwen 设置中的 {wanted}。")


def insert(source, index, entry, has_members, depth):
    nl = "\r\n" if "\r\n" in source else "\n"
    indent = "  " * depth
    fragment = nl.join(indent + line for line in entry.splitlines())
    tail = source[index + 1:]
    suffix = "" if tail.startswith(("\r", "\n")) else nl + (indent if has_members else indent[:-2])
    return source[:index + 1] + nl + fragment + ("," if has_members else "") + suffix + tail


def merge_hook(source, hook):
    if not source:
        return json.dumps({"hooks": {"PostToolUse": [hook]}}, ensure_ascii=False, indent=2) + "\n"
    view = json_view(source)
    data = json.loads(view)
    if not isinstance(data, dict):
        raise ValueError("Qwen 设置需要为 JSON 对象。")
    root = whitespace(view, 0)
    def encode(value):
        return json.dumps(value, ensure_ascii=False, indent=2)

    if "hooks" not in data:
        updated = insert(source, root, '"hooks": ' + encode({"PostToolUse": [hook]}), bool(data), 1)
    else:
        hooks = data["hooks"]
        if not isinstance(hooks, dict):
            raise ValueError("Qwen 的 hooks 设置需要为对象。")
        hooks_at = member(view, root, "hooks")
        if "PostToolUse" not in hooks:
            updated = insert(source, hooks_at, '"PostToolUse": ' + encode([hook]), bool(hooks), 2)
        else:
            entries = hooks["PostToolUse"]
            if not isinstance(entries, list):
                raise ValueError("Qwen 的 hooks.PostToolUse 设置需要为数组。")
            if hook in entries:
                return source
            updated = insert(source, member(view, hooks_at, "PostToolUse"), encode(hook), bool(entries), 3)
    json.loads(json_view(updated))
    return updated

"""Minimal unified-diff reader for turning review anchors into file lines."""

import re


HUNK = re.compile(r"^@@ -(?P<old>\d+)(?:,\d+)? \+(?P<new>\d+)(?:,\d+)? @@")


def _files(text: str):
    current = None
    hunks = []
    for line in text.splitlines():
        if line.startswith("diff --git "):
            if current:
                yield current, hunks
            parts = line.split(" b/", 1)
            current = parts[1].strip() if len(parts) == 2 else ""
            hunks = []
        elif current is None:
            continue
        elif line.startswith("+++ "):
            target = line[4:].strip()
            current = "" if target == "/dev/null" else target[2:] if target.startswith("b/") else target
        elif line.startswith("--- ") or line.startswith("index ") or line.startswith("new file ") \
                or line.startswith("deleted file ") or line.startswith("similarity ") \
                or line.startswith("rename ") or line.startswith("Binary files "):
            continue
        elif line.startswith("@@ "):
            match = HUNK.match(line)
            if match:
                hunks.append({"old": int(match["old"]), "new": int(match["new"]), "lines": []})
        elif hunks:
            hunks[-1]["lines"].append(line)
    if current:
        yield current, hunks


def changed_paths(text: str) -> list[str]:
    """Head-side paths touched by a patch, skipping deleted files and binaries."""
    paths = []
    for path, hunks in _files(text):
        if path and hunks and path not in paths:
            paths.append(path)
    return paths


def _ranges(numbers) -> list[tuple[int, int]]:
    ordered = sorted(set(numbers))
    if not ordered:
        return []
    ranges = [[ordered[0], ordered[0]]]
    for number in ordered[1:]:
        if number == ranges[-1][1] + 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    return [tuple(item) for item in ranges]


def old_side_anchors(text: str) -> dict[str, list[tuple[int, int]]]:
    """Line ranges in the pre-patch file that a fix removed or replaced."""
    output = {}
    for path, hunks in _files(text):
        if not path:
            continue
        removed = []
        insertions = []
        for hunk in hunks:
            old = hunk["old"]
            new = hunk["new"]
            hunk_removed = []
            added = False
            for line in hunk["lines"]:
                marker = line[:1] if line[:1] in {"+", "-", " "} else " "
                if marker == "-":
                    hunk_removed.append(old)
                    old += 1
                elif marker == "+":
                    added = True
                    new += 1
                else:
                    old += 1
                    new += 1
            removed.extend(hunk_removed)
            if not hunk_removed and added:
                insertions.append(max(1, hunk["old"]))
        anchors = _ranges(removed) or _ranges(insertions)
        if anchors:
            output[path] = anchors
    return output


def left_to_right(text: str) -> dict[str, dict[int, int]]:
    """Map an old-side line number onto the closest new-side line."""
    mapping = {}
    for path, hunks in _files(text):
        if not path:
            continue
        table = {}
        for hunk in hunks:
            old = hunk["old"]
            new = hunk["new"]
            last_new = max(1, new)
            for line in hunk["lines"]:
                marker = line[:1] if line[:1] in {"+", "-", " "} else " "
                if marker == "-":
                    table.setdefault(old, last_new)
                    old += 1
                elif marker == "+":
                    last_new = new
                    new += 1
                else:
                    table[old] = new
                    last_new = new
                    old += 1
                    new += 1
        mapping[path] = table
    return mapping


def map_anchor(text: str, path: str, line: int, side: str, total_lines: int) -> int:
    """Resolve a review-comment anchor to a line that exists in the head file."""
    if side == "right":
        return max(1, min(int(line), max(1, total_lines)))
    table = left_to_right(text).get(path, {})
    if line in table:
        return max(1, min(table[line], max(1, total_lines)))
    nearest = min(table, key=lambda key: abs(key - line)) if table else 1
    return max(1, min(table.get(nearest, 1), max(1, total_lines)))

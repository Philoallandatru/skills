"""Normalized benchmark case shared by every public corpus adapter."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


Prepare = Callable[[Path], tuple[dict, list[dict]]]


@dataclass(frozen=True)
class Case:
    """One review task: a pinned snapshot, a request, and reference findings."""

    id: str
    source: str
    mode: str
    language: str
    category: str
    difficulty: str
    title: str
    repo: str
    prepare: Prepare
    base: str = ""
    head: str = ""
    pr: int = 0
    clean: bool = False
    tags: tuple[str, ...] = ()
    reference: tuple[dict, ...] = ()
    scope: str = "file"

    def descriptor(self) -> dict:
        return {
            "id": self.id,
            "source": self.source,
            "mode": self.mode,
            "language": self.language,
            "category": self.category,
            "difficulty": self.difficulty,
            "clean": self.clean,
            "repo": self.repo,
            "base": self.base,
            "head": self.head,
            "pr": self.pr,
            "scope": self.scope,
            "tags": list(self.tags),
            "title": self.title,
            "reference_count": len(self.reference),
            "reference_files": sorted({item["file"] for item in self.reference}),
        }


def finding(identifier: str, file: str, start: int, end: int, cause: str, **extra) -> dict:
    item = {"id": identifier, "file": file, "start": int(start),
            "end": int(max(start, end)), "cause": str(cause).strip()}
    item.update({key: value for key, value in extra.items() if value not in (None, "")})
    return item


def clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"

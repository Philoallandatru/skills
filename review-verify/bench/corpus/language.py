"""Infer the dominant source language from repository-relative paths."""

from collections import Counter
from pathlib import PurePosixPath


EXTENSIONS = {
    ".py": "Python", ".pyi": "Python",
    ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".scala": "Scala",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript",
    ".go": "Go", ".rs": "Rust", ".rb": "Ruby", ".php": "PHP", ".swift": "Swift",
    ".c": "C", ".h": "C", ".cc": "C++", ".cpp": "C++", ".cxx": "C++", ".hpp": "C++", ".hh": "C++",
    ".cs": "C#", ".m": "Objective-C", ".mm": "Objective-C",
    ".vue": "Vue", ".svelte": "Svelte", ".sql": "SQL", ".sh": "Shell",
}


def from_paths(paths) -> str:
    counts = Counter()
    for path in paths:
        suffix = PurePosixPath(str(path)).suffix.lower()
        language = EXTENSIONS.get(suffix)
        if language:
            counts[language] += 1
    return counts.most_common(1)[0][0] if counts else "mixed"

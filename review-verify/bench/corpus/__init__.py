"""Pinned public code-review and PR-review corpora."""

from collections import Counter, defaultdict
import json
from random import Random

from .model import Case
from .sources import load_all


def catalog() -> dict[str, Case]:
    """Return every public case keyed by its stable identifier."""
    return {case.id: case for case in load_all()}


def stats(cases) -> dict:
    cases = list(cases)
    return {
        "cases": len(cases),
        "sources": dict(Counter(case.source for case in cases)),
        "modes": dict(Counter(case.mode for case in cases)),
        "languages": dict(Counter(case.language for case in cases)),
        "categories": dict(Counter(case.category for case in cases)),
        "difficulties": dict(Counter(case.difficulty for case in cases)),
        "clean_controls": sum(case.clean for case in cases),
        "reference_findings": sum(len(case.reference) for case in cases),
    }


def filter_cases(cases, *, sources=(), languages=(), categories=(), difficulties=(),
                 modes=(), clean=None, max_gold=None, ids=()):
    selected = []
    wanted_ids = set(ids)
    for case in cases:
        if wanted_ids and case.id not in wanted_ids:
            continue
        if sources and case.source not in sources:
            continue
        if languages and case.language not in languages:
            continue
        if categories and case.category not in categories:
            continue
        if difficulties and case.difficulty not in difficulties:
            continue
        if modes and case.mode not in modes:
            continue
        if clean is not None and case.clean is not clean:
            continue
        if max_gold is not None and len(case.reference) > max_gold:
            continue
        selected.append(case)
    return selected


def stratified_sample(cases, limit: int, seed: int = 20261206):
    """Sample evenly across source, mode, language, and difficulty."""
    if limit >= len(cases):
        return sorted(cases, key=lambda case: case.id)
    buckets = defaultdict(list)
    for case in sorted(cases, key=lambda item: item.id):
        buckets[case.source, case.mode, case.language, case.difficulty].append(case)
    random = Random(seed)
    for group in buckets.values():
        random.shuffle(group)
    chosen = []
    keys = sorted(buckets)
    while len(chosen) < limit and keys:
        for key in list(keys):
            if buckets[key]:
                chosen.append(buckets[key].pop())
                if len(chosen) >= limit:
                    break
            else:
                keys.remove(key)
    return sorted(chosen, key=lambda case: case.id)


def suite(name: str, cases, *, limit: int | None = None, seed: int = 20261206):
    cases = list(cases)
    if name == "full":
        ordered = sorted(cases, key=lambda case: case.id)
        return stratified_sample(ordered, limit, seed) if limit else ordered
    if name == "smoke":
        by_source = defaultdict(list)
        for case in sorted(cases, key=lambda item: item.id):
            by_source[case.source].append(case)
        return [case for group in by_source.values() for case in group[:1]]
    if name == "core":
        return balanced_sample(cases, limit or 100, seed)
    raise ValueError(f"Unknown corpus suite {name!r}")


def balanced_sample(cases, limit: int, seed: int = 20261206):
    """Give every source a quota, then stratify inside the source."""
    by_source = defaultdict(list)
    for case in cases:
        by_source[case.source].append(case)
    sources = sorted(by_source)
    if not sources:
        return []
    base, extra = divmod(limit, len(sources))
    chosen = []
    for index, source in enumerate(sources):
        quota = base + (1 if index < extra else 0)
        pool = by_source[source]
        clean = [case for case in pool if case.clean]
        faulty = [case for case in pool if not case.clean]
        clean_quota = min(len(clean), max(1, quota // 5)) if clean else 0
        picked = stratified_sample(clean, clean_quota, seed + index) if clean_quota else []
        picked += stratified_sample(faulty, quota - len(picked), seed + 100 + index)
        if len(picked) < quota:
            rest = [case for case in pool if case not in picked]
            picked += stratified_sample(rest, quota - len(picked), seed + 200 + index)
        chosen.extend(picked)
    return sorted(chosen, key=lambda case: case.id)


def write_catalog(path):
    cases = sorted(catalog().values(), key=lambda case: case.id)
    payload = {"protocol": "review-corpus.v1", "stats": stats(cases),
               "cases": [case.descriptor() for case in cases]}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload

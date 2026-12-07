"""Public corpus adapters."""

from . import aacr, codit, quixbugs, reviewbench, swcare


ADAPTERS = (reviewbench, aacr, swcare, codit, quixbugs)


def load_all() -> list:
    cases = []
    for adapter in ADAPTERS:
        cases.extend(adapter.cases())
    return cases

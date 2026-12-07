"""Original paired functional defects and clean controls. Probes stay outside the reviewer workspace."""

from dataclasses import dataclass
from difflib import unified_diff
from pathlib import Path
import subprocess
import sys
from textwrap import dedent


@dataclass(frozen=True)
class Family:
    name: str
    mode: str
    split: str
    brief: str
    files: dict[str, str]
    path: str
    clean: str
    faulty: str
    cause: str
    probe: str
    base: str = ""


FAMILIES = (
    Family(
        "a01", "code", "dev",
        "Shipping uses the account rate when the caller omits an override. An explicit nonnegative "
        "override replaces the rate. The HTTP layer calls quote_shipping after validating the request.",
        {
            "shipping/service.py": """
                from .rates import effective_rate


                def quote_shipping(weight, account_rate, override=None):
                    if override is not None and override < 0:
                        raise ValueError("negative rate")
                    if weight < 1:
                        raise ValueError("weight must be positive")
                    return weight * effective_rate(account_rate, override)
            """,
            "shipping/rates.py": """
                def effective_rate(default, override):
                    return default if override is None else override
            """,
        },
        "shipping/rates.py", "default if override is None else override", "override or default",
        "A supported override of 0 is falsy and uses the account rate, charging for a free rate.",
        "from shipping.service import quote_shipping\nassert quote_shipping(3, 9, 0) == 0",
    ),
    Family(
        "a02", "code", "dev",
        "The export API accepts a positive page size and a nonnegative offset. It returns a cursor "
        "only when at least one more row exists.",
        {
            "exports/routes.py": """
                from .paging import page_rows


                def export_rows(rows, offset, page_size):
                    if offset < 0 or page_size < 1:
                        raise ValueError("invalid export page")
                    return page_rows(rows, offset, page_size)
            """,
            "exports/paging.py": """
                def page_rows(rows, start, size):
                    end = start + size
                    return {"rows": rows[start:end], "next": end if end < len(rows) else None}
            """,
        },
        "exports/paging.py", "end < len(rows)", "end <= len(rows)",
        "If a valid page exactly exhausts the rows, it publishes a cursor to an empty next page.",
        "from exports.routes import export_rows\nassert export_rows([10, 20, 30, 40], 2, 2)['next'] is None",
    ),
    Family(
        "a03", "code", "holdout",
        "A Catalog instance can serve multiple locales. A product label must use the requested locale "
        "when present and otherwise return the English label. Every product has an English label and product data is stable for the lifetime of the instance.",
        {
            "labels/catalog.py": """
                from .translations import translate


                class Catalog:
                    def __init__(self, products):
                        self.products = products
                        self.cache = {}

                    def label(self, product, locale):
                        key = (product, locale)
                        if key not in self.cache:
                            self.cache[key] = translate(self.products[product], locale)
                        return self.cache[key]
            """,
            "labels/translations.py": """
                def translate(names, locale):
                    return names.get(locale, names["en"])
            """,
        },
        "labels/catalog.py", "key = (product, locale)", "key = product",
        "The per-instance cache key omits locale, so a product's first language leaks into subsequent locale requests.",
        "from labels.catalog import Catalog\nc = Catalog({1: {'en': 'Book', 'fr': 'Livre'}})\n"
        "assert c.label(1, 'fr') == 'Livre'\nassert c.label(1, 'en') == 'Book'",
    ),
    Family(
        "p01", "pr", "dev",
        "Extract inventory validation into a helper and keep the same batch semantics. "
        "Adjustments are integers. The batch aborts without changing balances if it has any negative adjustment.",
        {
            "inventory/rules.py": """
                def validate(adjustment):
                    if adjustment < 0:
                        raise ValueError("invalid adjustment")
            """,
            "inventory/batch.py": """
                from .rules import validate


                def apply_batch(balances, adjustments):
                    for amount in adjustments.values():
                        validate(amount)
                    for sku, amount in adjustments.items():
                        balances[sku] = balances.get(sku, 0) + amount
            """,
        },
        "inventory/batch.py",
        "def apply_batch(balances, adjustments):\n    for amount in adjustments.values():\n"
        "        validate(amount)\n    for sku, amount in adjustments.items():",
        "def apply_batch(balances, adjustments):\n    for sku, amount in adjustments.items():\n"
        "        validate(amount)",
        "Moving validation into the update loop lets an earlier valid adjustment mutate balances before a later one fails, violating atomicity.",
        "from inventory.batch import apply_batch\nbalances = {'a': 10}\n"
        "try:\n    apply_batch(balances, {'a': 3, 'b': -1})\nexcept ValueError:\n    pass\n"
        "else:\n    raise AssertionError('invalid batch accepted')\nassert balances == {'a': 10}",
        """
            def apply_batch(balances, adjustments):
                if any(amount < 0 for amount in adjustments.values()):
                    raise ValueError("invalid adjustment")
                for sku, amount in adjustments.items():
                    balances[sku] = balances.get(sku, 0) + amount
        """,
    ),
    Family(
        "p02", "pr", "dev",
        "Speed up task selection by sorting a copy of the queue. The public dispatcher returns urgent "
        "tasks first, keeps insertion order within a priority, and leaves the queue intact.",
        {
            "scheduler/dispatch.py": """
                from .selection import select


                def dispatch(queue, count):
                    if count < 0:
                        raise ValueError("negative dispatch limit")
                    return [item["id"] for item in select(queue, count)]
            """,
            "scheduler/selection.py": """
                def select(tasks, count):
                    ranked = sorted(tasks, key=lambda row: -row["priority"])
                    return ranked[:count]
            """,
        },
        "scheduler/selection.py", 'ranked = sorted(tasks, key=lambda row: -row["priority"])',
        'ranked = tasks\n    ranked.sort(key=lambda row: -row["priority"])',
        "The new sort mutates the caller-owned queue in place because ranked aliases tasks.",
        "from scheduler.dispatch import dispatch\na = {'id': 'a', 'priority': 1}\n"
        "b = {'id': 'b', 'priority': 2}\nqueue = [a, b]\n"
        "assert dispatch(queue, 1) == ['b']\nassert queue == [a, b]",
        """
            def select(tasks, count):
                urgent = list(tasks)
                selected = []
                while urgent and len(selected) < count:
                    best = max(range(len(urgent)), key=lambda index: urgent[index]["priority"])
                    selected.append(urgent.pop(best))
                return selected
        """,
    ),
    Family(
        "p03", "pr", "holdout",
        "Factor delivery-day arithmetic into a reusable helper. A parcel created at or after the cutoff starts "
        "counting on the following business day. One service day means one business day after acceptance.",
        {
            "deliveries/calendar.py": """
                from datetime import timedelta


                def next_business_day(day):
                    day = day + timedelta(days=1)
                    while day.weekday() >= 5:
                        day = day + timedelta(days=1)
                    return day


                def advance(day, count):
                    for _ in range(count):
                        day = next_business_day(day)
                    return day
            """,
            "deliveries/quotes.py": """
                from .calendar import advance, next_business_day


                def promised_date(created_at, cutoff_hour, service_days):
                    if service_days < 1:
                        raise ValueError("invalid service days")
                    accepted = created_at.date()
                    if created_at.hour >= cutoff_hour:
                        accepted = next_business_day(accepted)
                    return advance(accepted, service_days)
            """,
        },
        "deliveries/quotes.py", "advance(accepted, service_days)", "advance(created_at.date(), service_days)",
        "The new call ignores the already-adjusted acceptance day, so an after-cutoff parcel can promise delivery one business day early.",
        "from datetime import datetime, date\nfrom deliveries.quotes import promised_date\n"
        "assert promised_date(datetime(2026, 12, 4, 17), 16, 1) == date(2026, 12, 8)",
        """
            from .calendar import next_business_day


            def promised_date(created_at, cutoff_hour, service_days):
                if service_days < 1:
                    raise ValueError("invalid service days")
                accepted = created_at.date()
                if created_at.hour >= cutoff_hour:
                    accepted = next_business_day(accepted)
                for _ in range(service_days):
                    accepted = next_business_day(accepted)
                return accepted
        """,
    ),
)


def source(text):
    return dedent(text).strip("\n") + "\n"


def inputs(family, faulty):
    files = {name: source(text) for name, text in family.files.items()}
    target = files[family.path]
    if target.count(family.clean) != 1:
        raise ValueError(f"{family.name}: mutation must match once")
    changed = family.faulty if faulty else family.clean
    start = target.split(family.clean, 1)[0].count("\n") + 1
    files[family.path] = target.replace(family.clean, changed, 1)
    gold = [{"id": "G1", "file": family.path, "start": start, "end": start + changed.count("\n"),
             "cause": family.cause}] if faulty else []
    request = {"mode": family.mode, "brief": family.brief}
    if family.mode == "code":
        request["paths"] = [family.path.split("/", 1)[0]]
    else:
        name = family.path
        diff = unified_diff(source(family.base).splitlines(keepends=True), files[name].splitlines(keepends=True),
                            f"a/{name}", f"b/{name}")
        files["review.patch"] = "".join(diff)
        request["diff"] = "review.patch"
    return files, request, gold


def write_files(root: Path, files):
    for name, contents in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8", newline="\n")


def check_probe(root, family, should_pass):
    result = subprocess.run([sys.executable, "-B", "-c", family.probe], cwd=root,
                            capture_output=True, text=True, check=False)
    if should_pass and result.returncode:
        raise ValueError(f"{family.name}: clean/base probe failed\n{result.stderr}")
    if not should_pass and (result.returncode != 1 or "AssertionError" not in result.stderr):
        raise ValueError(f"{family.name}: faulty probe must fail an assertion\n{result.stderr}")

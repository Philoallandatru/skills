"""Create blinded finding judgments and score the native workflow records."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from benchmark import dump


def records(run):
    manifest = json.loads((run / "run.json").read_bytes())
    paths = [run / f"{case}-{strategy}-{repeat:02d}" / "result.json"
             for case in manifest["cases"] for strategy in manifest["strategies"]
             for repeat in range(1, manifest["repeats"] + 1)]
    missing = [path.parent.name for path in paths if not path.is_file()]
    if missing:
        raise ValueError(f"The run has not recorded {len(missing)} planned cases: {', '.join(missing)}")
    for path in paths:
        result = json.loads(path.read_bytes())
        gold = json.loads(path.with_name("gold.json").read_bytes())
        yield result, gold


def judgment_id(case, finding):
    content = {key: value for key, value in finding.items() if key != "id"}
    payload = json.dumps([case, content], ensure_ascii=False, sort_keys=True).encode("utf-8")
    return sha256(payload).hexdigest()[:16]


def prepare(run, out):
    tasks = {}
    for result, gold in records(run):
        context_file = next(run.glob(f"{result['case']}-{result['strategy']}-*/context.json"), None)
        contexts = json.loads(context_file.read_bytes()) if context_file and context_file.is_file() else {}
        for finding in result["candidates"] + result["findings"]:
            if finding["anchor_exists"]:
                key = judgment_id(result["case"], finding)
                tasks[key] = {"case": result["case"], "mode": result["mode"],
                              "finding": {k: v for k, v in finding.items() if k not in {"id", "anchor_exists"}},
                              "gold": gold, "context": contexts.get(finding["id"], {}),
                              "label": "unresolved"}
    dump(out, dict(sorted(tasks.items())))
    print(f"{len(tasks)} distinct judgments in {out}")


def labels_for(result, gold, judgments, stage):
    known = {item["id"] for item in gold}
    for finding in result[stage]:
        key = judgment_id(result["case"], finding)
        label = judgments.get(key, {}).get("label", "unresolved") if finding["anchor_exists"] else "false"
        if label in {"false", "unresolved"}:
            yield finding["id"], label
        elif label.startswith("gold:") and label[5:] in known:
            yield finding["id"], label
        elif label == "extra":
            yield finding["id"], f"extra:{key}"
        elif label.startswith("extra:") and label[6:].strip():
            yield finding["id"], label
        else:
            raise ValueError(f"Invalid label for judgment {key}: {label}")


def ratio(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else None


def score(run, judgments, stage, by="mode", budget=8):
    by_group = defaultdict(Counter)
    latencies = defaultdict(list)
    for result, gold in records(run):
        group = (result.get(by) or result.get("source") or "unknown"), result["strategy"]
        counts = by_group[group]
        labels = dict(labels_for(result, gold, judgments, stage))
        distinct = set(labels.values())
        matched = sum(label.startswith("gold:") for label in distinct)
        expected = min(len(gold), budget)
        extras = sum(label.startswith("extra:") for label in distinct)
        unresolved = sum(label == "unresolved" for label in labels.values())
        false = sum(label == "false" for label in labels.values())
        duplicates = len(labels) - matched - extras - unresolved - false
        counts.update({"cases": 1, "completed": int(result["status"] == "complete"), "gold": len(gold),
                       "hit": matched, "extra": extras, "false": false, "unresolved": unresolved,
                       "duplicates": duplicates, "reported": len(labels),
                       "budget_expected": expected, "budget_hit": min(matched, expected)})
        if result["clean_control"]:
            counts.update({"clean_cases": 1, "clean_reported": int(bool(labels)),
                           "clean_false_alarm": int(bool(false or duplicates)),
                           "clean_uncertain": int((bool(unresolved) or result["status"] != "complete")
                                                  and not (false or duplicates))})
        if stage == "findings" and result["strategy"] in {"verified", "deep"}:
            candidates = dict(labels_for(result, gold, judgments, "candidates"))
            for verdict in result["verdicts"]:
                label = candidates.get(verdict["id"], "unresolved")
                if verdict["verdict"] in {"refuted", "insufficient"} and label.startswith(("gold:", "extra:")):
                    counts["valid_candidates_withheld"] += 1
                if verdict["verdict"] == "refuted" and label == "false":
                    counts["false_candidates_refuted"] += 1
                if verdict["verdict"] == "duplicate":
                    counts["duplicate_candidates_merged"] += 1
        latencies[group].append(result["seconds"])
    if not by_group:
        raise ValueError("The run has no review records.")
    output = []
    for group, counts in sorted(by_group.items()):
        supported = counts["hit"] + counts["extra"]
        output.append({by: group[0], "strategy": group[1], **counts,
                       "known_gold_recall": ratio(counts["hit"], counts["gold"]),
                       f"recall_at_{budget}": ratio(counts["budget_hit"], counts["budget_expected"]),
                       "precision_lower": ratio(supported, counts["reported"]),
                       "precision_upper": ratio(supported + counts["unresolved"], counts["reported"]),
                       "clean_report_rate": ratio(counts["clean_reported"], counts["clean_cases"]),
                       "clean_false_alarm_lower": ratio(counts["clean_false_alarm"], counts["clean_cases"]),
                       "clean_false_alarm_upper": ratio(counts["clean_false_alarm"] + counts["clean_uncertain"],
                                                        counts["clean_cases"]),
                       "median_wall_seconds": round(median(latencies[group]), 2)})
    return output


def paired_reviews(run, strategy, judgments):
    repetitions = Counter()
    pairs = {}
    for result, gold in records(run):
        if result["strategy"] != strategy:
            continue
        case = result["case"]
        repetitions[case] += 1
        labels = [label for _, label in labels_for(result, gold, judgments, "findings")]
        supported = {label for label in labels if label.startswith(("gold:", "extra:"))}
        noise = {"false": labels.count("false"), "unresolved": labels.count("unresolved"),
                 "duplicates": len(labels) - len(supported) - labels.count("false") - labels.count("unresolved")}
        pairs[case, repetitions[case]] = (result, gold, supported, noise)
    return pairs


def compare(before_run, after_run, before_strategy, after_strategy, before_judgments, after_judgments):
    before_config, after_config = (json.loads((run / "run.json").read_bytes()) for run in (before_run, after_run))
    for setting in ("model", "qwen_version"):
        if before_config[setting] != after_config[setting]:
            raise ValueError(f"The two runs use different {setting} values.")
    before = paired_reviews(before_run, before_strategy, before_judgments)
    after = paired_reviews(after_run, after_strategy, after_judgments)
    common = before.keys() & after.keys()
    if not common:
        raise ValueError("No matching case and repeat exists for those strategies.")
    output = {"model": before_config["model"], "before": before_strategy, "after": after_strategy,
              "only_before": sorted(before.keys() - common), "only_after": sorted(after.keys() - common), "pairs": []}
    for case, repeat in sorted(common):
        first, first_gold, first_valid, first_noise = before[case, repeat]
        second, second_gold, second_valid, second_noise = after[case, repeat]
        if first_gold != second_gold or first["mode"] != second["mode"]:
            raise ValueError(f"Reference case changed between runs: {case}")
        output["pairs"].append({
            "case": case, "repeat": repeat, "mode": first["mode"], "clean_control": first["clean_control"],
            "supported_before": sorted(first_valid), "supported_after": sorted(second_valid),
            "added": sorted(second_valid - first_valid), "lost": sorted(first_valid - second_valid),
            "noise_before": first_noise, "noise_after": second_noise,
            "status_before": first["status"], "status_after": second["status"],
            "seconds_before": first["seconds"], "seconds_after": second["seconds"],
        })
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    packet = commands.add_parser("prepare")
    packet.add_argument("run", type=Path)
    packet.add_argument("--out", type=Path, required=True)
    summary = commands.add_parser("score")
    summary.add_argument("run", type=Path)
    summary.add_argument("--judgments", type=Path, required=True)
    summary.add_argument("--stage", choices=["findings", "candidates"], default="findings")
    summary.add_argument("--by", choices=["mode", "source", "language", "difficulty"], default="mode")
    summary.add_argument("--budget", type=int, default=8)
    paired = commands.add_parser("compare")
    paired.add_argument("before_run", type=Path)
    paired.add_argument("after_run", type=Path)
    paired.add_argument("--before-judgments", type=Path, required=True)
    paired.add_argument("--after-judgments", type=Path, required=True)
    paired.add_argument("--before-strategy", default="plain")
    paired.add_argument("--after-strategy", default="verified")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            if args.out.exists():
                raise ValueError("Choose a new judgments file to preserve existing work.")
            prepare(args.run, args.out)
        elif args.command == "score":
            data = json.loads(args.judgments.read_bytes())
            print(json.dumps(score(args.run, data, args.stage, args.by, args.budget),
                             ensure_ascii=False, indent=2))
        else:
            before = json.loads(args.before_judgments.read_bytes())
            after = json.loads(args.after_judgments.read_bytes())
            print(json.dumps(compare(args.before_run, args.after_run, args.before_strategy, args.after_strategy,
                                     before, after), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

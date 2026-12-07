"""QuixBugs: forty single-defect Python programs and their corrected twins."""

from difflib import SequenceMatcher
import re
from pathlib import Path
from zipfile import ZipFile

from ..model import Case, clip, finding
from ..store import download


PIN = "4257f44b0ff1181dedaedee6a447e133219fcebf"
ZIP = f"https://codeload.github.com/jkoppel/QuixBugs/zip/{PIN}"
SPEC = re.compile(r'"""\s*(.*?)\s*"""', re.DOTALL)
BLOCK = re.compile(r'^\s*"""', re.MULTILINE)


def _code_part(text: str) -> str:
    match = BLOCK.search(text)
    return (text[:match.start()] if match else text).rstrip()


def _programs():
    archive = download(ZIP, f"quixbugs-{PIN[:8]}.zip")
    programs = []
    with ZipFile(archive) as contents:
        root = contents.namelist()[0].split("/", 1)[0]
        names = sorted(
            Path(name).name for name in contents.namelist()
            if name.startswith(f"{root}/python_programs/") and name.endswith(".py")
            and not name.endswith("_test.py") and Path(name).name not in {"node.py"})
        for name in names:
            correct = f"{root}/correct_python_programs/{name}"
            if correct not in contents.namelist():
                continue
            buggy_text = contents.read(f"{root}/python_programs/{name}").decode("utf-8", errors="replace")
            correct_text = contents.read(correct).decode("utf-8", errors="replace")
            match = SPEC.search(buggy_text)
            spec = clip(match.group(1) if match else name, 1500)
            programs.append({"name": Path(name).stem, "buggy": buggy_text,
                             "code": _code_part(buggy_text),
                             "correct": _code_part(correct_text), "spec": spec})
    return programs


def _causes(buggy: str, correct: str) -> list[tuple[int, int, str]]:
    old = buggy.splitlines()
    new = correct.splitlines()
    output = []
    for tag, old_start, old_end, new_start, new_end in SequenceMatcher(None, old, new).get_opcodes():
        if tag == "equal":
            continue
        before = " ".join(line.strip() for line in old[old_start:old_end] if line.strip())[:300]
        after = " ".join(line.strip() for line in new[new_start:new_end] if line.strip())[:300]
        if not before and not after:
            continue
        output.append((old_start + 1, max(old_start + 1, old_end),
                       f"Reference implementation has `{after}` where this code has `{before}`."))
    return output


def cases():
    output = []
    for position, program in enumerate(_programs(), 1):
        name = program["name"]
        anchors = _causes(program["code"], program["correct"])
        gold = [finding(f"G{index}", "program.py", start, end,
                        f"{cause} QuixBugs case {name}.")
                for index, (start, end, cause) in enumerate(anchors, 1)]

        def prepare(root: Path, program=program, gold=gold, clean=False):
            body = program["correct"] if clean else program["code"]
            (root / "program.py").write_text(f'{body}\n\n"""\n{program["spec"]}\n"""\n', encoding="utf-8")
            (root / "spec.txt").write_text(program["spec"] + "\n", encoding="utf-8")
            return ({"mode": "code", "paths": ["program.py"], "brief": program["spec"]},
                    [] if clean else [dict(item) for item in gold])

        def clean_prepare(root: Path, program=program, prepare=prepare):
            return prepare(root, program=program, clean=True)

        output.append(Case(id=f"qb{position:03d}", source="quixbugs", mode="code", language="Python",
                           category="algorithmic", difficulty="easy", title=name, repo="jkoppel/QuixBugs",
                           prepare=prepare, reference=tuple(gold), scope="file",
                           tags=("single-line", "spec-driven")))
        output.append(Case(id=f"qb-clean-{position:03d}", source="quixbugs", mode="code",
                           language="Python", category="algorithmic", difficulty="easy",
                           title=f"{name} (corrected twin)", repo="jkoppel/QuixBugs",
                           prepare=clean_prepare, clean=True, scope="file",
                           tags=("single-line", "clean-control")))
    return output

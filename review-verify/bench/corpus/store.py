"""Pinned downloads and partial-clone snapshots used by corpus adapters."""

from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import threading
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


CACHE = Path(__file__).resolve().parents[1] / ".cache"
USER_AGENT = "qwen-review-verify-benchmark/1.0"
_LOCKS_GUARD = threading.Lock()
_LOCKS: dict[str, threading.Lock] = {}


def _lock_for(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def _slug(value: str) -> str:
    cleaned = "".join(character if character.isalnum() or character in "-._" else "-" for character in value)
    return cleaned.strip("-")[:120]


def download(url: str, name: str | None = None, *, retries: int = 3) -> Path:
    """Download once into the shared cache and return the local path."""
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / (name or _slug(sha256(url.encode()).hexdigest()[:20]))
    if target.is_file() and target.stat().st_size:
        return target
    with _lock_for(f"download:{target.name}"):
        if target.is_file() and target.stat().st_size:
            return target
        partial = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        last_error: Exception | None = None
        for _ in range(retries):
            try:
                request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
                with urlopen(request, timeout=180) as response, partial.open("wb") as output:
                    shutil.copyfileobj(response, output)
                if partial.stat().st_size == 0:
                    raise OSError(f"{url} returned an empty body")
                partial.replace(target)
                return target
            except (HTTPError, URLError, OSError) as error:
                last_error = error
            finally:
                partial.unlink(missing_ok=True)
        raise OSError(f"Cannot download {url}: {last_error}")


def load_json(url: str, name: str | None = None):
    return json.loads(download(url, name).read_text(encoding="utf-8"))


def repo_cache(repo: str, commit: str, pr: int | None = None) -> Path:
    """Return a bare partial clone that contains the commit's trees."""
    target = CACHE / "git" / f"{_slug(repo.replace('/', '--'))}-{commit[:12]}"
    if (target / "REVIEW_CACHE_OK").is_file():
        return target
    with _lock_for(f"repo:{target.name}"):
        if (target / "REVIEW_CACHE_OK").is_file():
            return target
        partial = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        shutil.rmtree(partial, ignore_errors=True)
        _git("init", "--bare", "-q", str(partial))
        _git("-C", str(partial), "remote", "add", "origin", f"https://github.com/{repo}.git")
        try:
            _git("-C", str(partial), "fetch", "--quiet", "--depth=1", "--filter=blob:none",
                 "origin", commit)
        except subprocess.CalledProcessError:
            if not pr:
                shutil.rmtree(partial, ignore_errors=True)
                raise
            # Fork commits are not served by the upstream repository. The PR ref is.
            _git("-C", str(partial), "fetch", "--quiet", "--depth=1", "--filter=blob:none",
                 "origin", f"refs/pull/{pr}/head")
            commit = _git("-C", str(partial), "rev-parse", "FETCH_HEAD").stdout.decode().strip()
        (partial / "REVIEW_CACHE_OK").write_text(commit + "\n", encoding="utf-8")
        try:
            partial.rename(target)
        except OSError:
            shutil.rmtree(partial, ignore_errors=True)
        return target


def _git(*args: str, input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    completed = subprocess.run(["git", *args], input=input_bytes, capture_output=True, check=False)
    if completed.returncode:
        message = completed.stderr.decode("utf-8", errors="replace")[:800]
        raise subprocess.CalledProcessError(completed.returncode, ["git", *args], completed.stdout, message)
    return completed


def resolved_commit(cache: Path) -> str:
    return (cache / "REVIEW_CACHE_OK").read_text(encoding="utf-8").strip()


def _tree_entries(cache: Path, commit: str) -> dict[str, tuple[str, str, str]]:
    output = _git("-C", str(cache), "ls-tree", "-r", "-z", commit).stdout
    entries = {}
    for record in output.split(b"\0"):
        if not record:
            continue
        header, _, path = record.partition(b"\t")
        parts = header.decode("ascii", errors="replace").split()
        if len(parts) != 3:
            continue
        mode, kind, sha = parts
        entries[path.decode("utf-8", errors="replace")] = (mode, kind, sha)
    return entries


def tree_paths(repo: str, commit: str, pr: int | None = None) -> list[str]:
    cache = repo_cache(repo, commit, pr)
    return list(_tree_entries(cache, resolved_commit(cache)))


def materialize(root: Path, repo: str, commit: str, paths, *, full: bool = False,
                index: dict | None = None, pr: int | None = None) -> tuple[list[str], str]:
    """Extract the requested paths (or everything) from a pinned commit."""
    root.mkdir(parents=True, exist_ok=True)
    cache = repo_cache(repo, commit, pr)
    commit = resolved_commit(cache)
    entries = _tree_entries(cache, commit)
    if full:
        selected = [path for path, (_, kind, _) in entries.items() if kind == "blob"]
    else:
        wanted = []
        for path in paths:
            normalized = str(PurePosixPath(str(path).replace("\\", "/")))
            if normalized.startswith("./"):
                normalized = normalized[2:]
            if normalized in entries and entries[normalized][1] == "blob" and normalized not in wanted:
                wanted.append(normalized)
        selected = wanted
    if selected:
        shas = [entries[path][2] for path in selected]
        stdout = _git("-C", str(cache), "cat-file", "--batch",
                      input_bytes=("\n".join(shas) + "\n").encode()).stdout
        cursor = 0
        for path, sha in zip(selected, shas):
            newline = stdout.find(b"\n", cursor)
            if newline < 0:
                raise ValueError(f"Truncated git cat-file stream at {path}")
            header = stdout[cursor:newline].decode("ascii", errors="replace").split()
            cursor = newline + 1
            if len(header) < 3 or header[1] != "blob":
                continue
            size = int(header[2])
            content = stdout[cursor:cursor + size]
            cursor += size + 1
            target = root.joinpath(*PurePosixPath(path).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    if index is not None:
        write_index(root, {**index, "repo": repo, "commit": commit,
                           "materialized": selected, "repository_paths": len(entries),
                           "index": list(entries)[:4000]})
    return selected, commit


def write_index(root: Path, payload: dict) -> Path:
    folder = root / ".review-context"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "index.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                      encoding="utf-8")
    return target


def github_diff(repo: str, base: str, head: str, *, pr: int | None = None) -> str:
    """Fetch a unified patch for a PR head, falling back between endpoints."""
    candidates = []
    if pr:
        candidates.append((f"https://github.com/{repo}/pull/{pr}.diff",
                           f"{_slug(repo.replace('/', '--'))}-pr{pr}-{head[:8]}.diff"))
    candidates.append((f"https://github.com/{repo}/compare/{base}...{head}.diff",
                       f"{_slug(repo.replace('/', '--'))}-{base[:8]}-{head[:8]}.diff"))
    errors = []
    for url, name in candidates:
        try:
            text = download(url, name).read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            errors.append(str(error))
            continue
        if text.startswith("diff --git "):
            return text
        errors.append(f"{url} did not return a unified patch")
    raise ValueError(f"No unified patch for {repo} {base}...{head}: {'; '.join(errors)}")

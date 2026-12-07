"""Start an isolated Qwen Code review session using a single loopback model."""

import argparse
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


DEFAULT_ENDPOINT = "http://127.0.0.1:8080/v1"
KEY_NAME = "QWEN_REVIEW_LOOPBACK_TOKEN"
PACKAGE = Path(__file__).resolve().parents[3]
REQUIRED_CHUNKS = ("workflow-2FCMBTBZ.js", "chunk-VSNPOSDN.js")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def model_endpoint(url, model, key):
    parts = urlsplit(url)
    try:
        loopback = ipaddress.ip_address(parts.hostname or "").is_loopback
    except ValueError:
        loopback = False
    if parts.scheme != "http" or not loopback or "@" in parts.netloc or parts.query or parts.fragment:
        raise ValueError("Use an HTTP loopback model URL, such as http://127.0.0.1:8080/v1.")
    url = url.rstrip("/")
    client = build_opener(ProxyHandler({}), NoRedirect())
    with client.open(Request(f"{url}/models", headers={"Authorization": f"Bearer {key}"})) as response:
        models = [item["id"] for item in json.load(response)["data"]]
    if not model and len(models) == 1:
        model = models[0]
    if model not in models:
        raise ValueError("Select a model ID exposed by the supplied loopback endpoint.")
    return url, model


def qwen_command(entry=None):
    entry = entry or os.environ.get("QWEN_REVIEW_CLI_ENTRY")
    package_roots = []
    if entry:
        package_roots.append(Path(entry).resolve().parent)
    else:
        config = Path(os.environ.get("QWEN_HOME", Path.home() / ".qwen")).expanduser()
        for active in sorted((config / "updates/npm").glob("*/active.json")):
            try:
                version = json.loads(active.read_bytes())["version"]
                package_roots.append(active.parent / "versions" / version / "node_modules/@qwen-code/qwen-code")
            except (OSError, ValueError, KeyError):
                continue
        npm_bin = shutil.which("qwen")
        if npm_bin:
            package_roots.append(Path(npm_bin).resolve().parent / "node_modules/@qwen-code/qwen-code")
    for root in package_roots:
        cli = root / "cli.js"
        if cli.is_file() and all((root / "chunks" / name).is_file() for name in REQUIRED_CHUNKS):
            return ["node", "--expose-gc", "--import", Path(__file__).with_name("local-runtime.mjs").as_uri(), str(cli)]
    raise ValueError("Supply the compatible Qwen Code 0.22.0 package with --qwen-entry.")


def profile(home, endpoint, model, key, project_skill=False):
    home.mkdir()
    disabled_levels = ["user" if project_skill else "project", "extension", "bundled"]
    settings = {
        "security": {"auth": {"selectedType": "openai"}},
        "model": {"name": model, "maxWallTimeSeconds": -1, "maxSessionTurns": -1},
        "modelProviders": {"openai": [{"id": model, "baseUrl": endpoint, "envKey": KEY_NAME,
                                         "contextWindowSize": 262144, "generationConfig": {"timeout": 0}}]},
        "telemetry": {"enabled": False},
        "general": {"disableAutoUpdate": True},
        "skills": {"disabledLevels": disabled_levels},
        "tools": {"computerUse": {"enabled": False}},
        "permissions": {"deny": ["computer_use__*", "enter_worktree", "exit_worktree", "send_message", "record_artifact"]},
    }
    (home / "settings.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")
    env = os.environ.copy()
    for variable in tuple(env):
        if variable.upper() in {"HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "OPENAI_BASE_URL", "OPENAI_MODEL",
                                "OPENAI_API_KEY", "QWEN_CODE_DISABLE_WORKFLOWS", "QWEN_CODE_WORKFLOW_NAME_ONLY",
                                "QWEN_CODE_SAFE_MODE", "QWEN_CODE_SYSTEM_SETTINGS_PATH",
                                "QWEN_CODE_SYSTEM_DEFAULTS_PATH", "QWEN_CODE_RELAUNCH_ARGS"}:
            env.pop(variable)
    env.update({
        "QWEN_HOME": str(home), "QWEN_CODE_ENABLE_WORKFLOWS": "1", "QWEN_CODE_TOOL_EXECUTION_TIMEOUT_MS": "0",
        "QWEN_CODE_API_TIMEOUT_MS": "0", "QWEN_STREAM_IDLE_TIMEOUT_MS": "0", "QWEN_STREAM_MAX_LIFETIME_MS": "0",
        "NO_PROXY": urlsplit(endpoint).hostname, "REVIEW_VERIFY_ENDPOINT": endpoint, "REVIEW_VERIFY_MODEL": model,
        KEY_NAME: key,
    })
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qwen-entry")
    parser.add_argument("--base-url", default=DEFAULT_ENDPOINT)
    parser.add_argument("--model")
    parser.add_argument("--key-env", default=KEY_NAME)
    args = parser.parse_args()
    try:
        key = os.environ.get(args.key_env) or "loopback"
        endpoint, model = model_endpoint(args.base_url, args.model, key)
        command = qwen_command(args.qwen_entry)
        with TemporaryDirectory(prefix="review-qwen-") as temporary:
            home = Path(temporary) / "profile"
            env = profile(home, endpoint, model, key)
            artifacts = ("skills/review-verify", "agents/review-verify-finder.md",
                         "agents/review-verify-verifier.md", "workflows/review-verify-run.js")
            for name in artifacts:
                source, target = PACKAGE / name, home / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if source.is_dir():
                    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
                else:
                    shutil.copyfile(source, target)
            return subprocess.run([*command, "--auth-type", "openai", "--model", model], env=env).returncode
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())

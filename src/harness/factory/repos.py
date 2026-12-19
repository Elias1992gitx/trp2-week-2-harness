"""Creates product repositories and issues on GitHub, and pushes the harness's commits.

The product repo is built locally by the factory (`products/<product>`, commits by the bot
identity, issues as `issues/NNN.md`). `publish` makes it public on GitHub:

1. create the repository if it is missing (same visibility as the harness repository);
2. refuse if any tracked file holds something shaped like a secret;
3. push `main` (the token travels in a git config header set through the environment,
   never on the command line or in `.git/config`);
4. open each issue file as a GitHub issue, in order, so `Refs #N` in commits points at it.

Needs GITHUB_TOKEN in .env (classic token, `repo` scope). Without it nothing is published.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from harness.traffic import idempotency

API = "https://api.github.com"
HARNESS_REPO = "trp2-week-2-harness"
SECRET_SHAPES = re.compile(r"swrelay\.v1\.|sk-or-[A-Za-z0-9]|ghp_[A-Za-z0-9]{20}|github_pat_")


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def _token() -> str:
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return ""  # tests never publish
    tok = os.environ.get("GITHUB_TOKEN", "")
    if not tok:
        from dotenv import dotenv_values

        tok = dotenv_values(".env").get("GITHUB_TOKEN") or ""
    return tok


def _api(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    req = urllib.request.Request(
        API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {_token()}", "Accept": "application/vnd.github+json",
                 "User-Agent": "trp2-harness", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.load(e)
        except Exception:
            return e.code, {}


def repo_name(product_id: str) -> str:
    return f"trp2-{product_id}"[:100]


def _owner() -> str:
    status, me = _api("GET", "/user")
    if status != 200:
        raise RuntimeError(f"GitHub token refused ({status})")
    return me["login"]


def ensure_repo(owner: str, name: str, description: str) -> dict[str, Any]:
    status, repo = _api("GET", f"/repos/{owner}/{name}")
    if status == 200:
        return repo
    _, harness = _api("GET", f"/repos/{owner}/{HARNESS_REPO}")
    private = bool((harness or {}).get("private", False))
    status, repo = _api("POST", "/user/repos", {"name": name, "description": description[:300],
                                                 "private": private, "has_issues": True,
                                                 "auto_init": False})
    if status != 201:
        raise RuntimeError(f"could not create {name} ({status}: {str(repo)[:200]})")
    _log(f"created GitHub repository {owner}/{name} ({'private' if private else 'public'})")
    return repo


def _secret_scan(path: Path) -> None:
    files = subprocess.run(["git", "-C", str(path), "ls-files"], capture_output=True, text=True,
                           check=True).stdout.split()
    for f in files:
        p = path / f
        if p.is_file() and SECRET_SHAPES.search(p.read_text(errors="ignore")):
            raise RuntimeError(f"secret-shaped text in {f}; not publishing")


def _push(path: Path, owner: str, name: str) -> None:
    basic = base64.b64encode(f"x-access-token:{_token()}".encode()).decode()
    env = dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
               GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {basic}", GIT_TERMINAL_PROMPT="0")
    url = f"https://github.com/{owner}/{name}.git"
    out = subprocess.run(["git", "-C", str(path), "push", "-q", url, "main"], env=env,
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"push failed: {out.stderr.replace(basic, '***')[:300]}")


def _open_issues(path: Path, owner: str, name: str) -> int:
    store = idempotency.store()
    opened = 0
    for f in sorted((path / "issues").glob("*.md")):
        n = int(f.stem)
        key = f"{owner}/{name}#{n}"
        if store.get("gh_issues", key):
            continue
        status, existing = _api("GET", f"/repos/{owner}/{name}/issues/{n}")
        if status != 200:
            lines = f.read_text().splitlines()
            title = re.sub(r"^#\s*#\d+\s*", "", lines[0]).strip() if lines else f"Issue {n}"
            body = "\n".join(lines[1:]).strip() + f"\n\n_Opened from `issues/{f.name}` by the harness._"
            status, existing = _api("POST", f"/repos/{owner}/{name}/issues", {"title": title, "body": body})
            if status != 201:
                raise RuntimeError(f"issue {n} not opened ({status})")
            if existing.get("number") != n:
                _log(f"warning: issues/{f.name} became GitHub issue #{existing.get('number')}")
            opened += 1
        store.put("gh_issues", key, {"number": existing.get("number"), "url": existing.get("html_url")})
    return opened


def publish(product_id: str, products_dir: Path = Path("products")) -> str | None:
    """Create (if needed) and push a product repo, then open its issues. Returns its URL."""
    if not _token():
        _log(f"publish {product_id}: no GITHUB_TOKEN; kept local")
        return None
    path = products_dir / product_id
    if not (path / ".git").exists():
        raise RuntimeError(f"{path} is not a product repository")
    _secret_scan(path)
    owner, name = _owner(), repo_name(product_id)
    repo = ensure_repo(owner, name, f"Product built by the TRP2 delivery harness: {product_id}")
    _push(path, owner, name)
    opened = _open_issues(path, owner, name)
    url = repo.get("html_url") or f"https://github.com/{owner}/{name}"
    idempotency.store().put("gh_repos", product_id, {"url": url, "pushed_at": time.time()})
    _log(f"published {product_id} -> {url} ({opened} issues opened)")
    return url

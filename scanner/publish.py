"""Save a scan's data/ files back to the GitHub repo as one commit, through GitHub's REST API.

Used by the app's Run scan button: files written on Streamlit Community Cloud vanish when the app restarts, so the
snapshot, scorecard and logs only last if they are committed. Needs two secrets:
    GITHUB_TOKEN   fine-grained personal access token, this repository only, Contents: read and write
    GITHUB_REPO    "owner/name", e.g. "jrhea815/earnings-evaluator"   (GITHUB_BRANCH optional, default "main")
Without them the scan still works; its results last until the app restarts.
"""
from __future__ import annotations

import base64
from pathlib import Path

import requests

API = "https://api.github.com"
KEEP = ("snapshots/", "latest.json", ".csv")          # data/ files that belong in the repo (not cache, models, tmp)


def tracked(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    if rel.startswith(("cache/", "models/")) or rel.endswith((".tmp", ".lock")) or "/." in "/" + rel:
        return False
    return rel.startswith("snapshots/") and rel.endswith(".json.gz") or rel in ("latest.json",) or \
        ("/" not in rel and rel.endswith(".csv"))


def listing(data_dir: Path) -> dict[str, float]:
    """{relative path: mtime} for the data/ files that belong in the repo."""
    out = {}
    for p in Path(data_dir).rglob("*"):
        if p.is_file():
            rel = p.relative_to(data_dir).as_posix()
            if tracked(rel):
                out[rel] = p.stat().st_mtime
    return out


def changes(before: dict[str, float], after: dict[str, float]) -> tuple[list[str], list[str]]:
    """(new or modified, deleted) between two listings."""
    upsert = sorted(k for k, t in after.items() if k not in before or t > before[k])
    delete = sorted(k for k in before if k not in after)
    return upsert, delete


def settings_from(secrets) -> dict | None:
    tok, repo = secrets.get("GITHUB_TOKEN"), secrets.get("GITHUB_REPO")
    if not tok or not repo or "/" not in str(repo):
        return None
    return {"token": str(tok), "repo": str(repo), "branch": str(secrets.get("GITHUB_BRANCH", "main"))}


class PublishError(Exception):
    pass


def commit_files(cfg: dict, data_dir: Path, upsert: list[str], delete: list[str], message: str,
                 prefix: str = "data", session=None, retries: int = 1) -> str:
    """One commit on cfg['branch'] adding/updating `upsert` and removing `delete` (paths relative to data_dir).
    Returns the new commit sha. Retries once if the branch moved meanwhile (e.g. scan.bat pushed)."""
    if not upsert and not delete:
        return ""
    http = session or requests.Session()
    h = {"Authorization": f"Bearer {cfg['token']}", "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "earnings-evaluator"}
    base = f"{API}/repos/{cfg['repo']}/git"

    def call(method, url, **kw):
        r = http.request(method, url, headers=h, timeout=30, **kw)
        if r.status_code >= 300:
            raise PublishError(f"GitHub {method} {url.split('/git/')[-1]}: {r.status_code} {r.text[:160]}")
        return r.json()

    blobs = {}
    for rel in upsert:
        content = base64.b64encode((Path(data_dir) / rel).read_bytes()).decode()
        blobs[rel] = call("POST", f"{base}/blobs", json={"content": content, "encoding": "base64"})["sha"]
    for attempt in range(retries + 1):
        head = call("GET", f"{base}/ref/heads/{cfg['branch']}")["object"]["sha"]
        tree_sha = call("GET", f"{base}/commits/{head}")["tree"]["sha"]
        tree = [{"path": f"{prefix}/{rel}", "mode": "100644", "type": "blob", "sha": sha} for rel, sha in blobs.items()]
        if delete:                                   # only remove paths the repo actually has
            have = {x["path"] for x in call("GET", f"{base}/trees/{tree_sha}", params={"recursive": "1"})["tree"]}
            tree += [{"path": f"{prefix}/{rel}", "mode": "100644", "type": "blob", "sha": None}
                     for rel in delete if f"{prefix}/{rel}" in have]
        new_tree = call("POST", f"{base}/trees", json={"base_tree": tree_sha, "tree": tree})["sha"]
        commit = call("POST", f"{base}/commits", json={"message": message, "tree": new_tree, "parents": [head]})["sha"]
        try:
            call("PATCH", f"{base}/refs/heads/{cfg['branch']}", json={"sha": commit, "force": False})
            return commit
        except PublishError as e:
            if attempt >= retries or "422" not in str(e):
                raise
    raise PublishError("branch kept moving")

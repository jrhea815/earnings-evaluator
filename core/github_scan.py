"""Start the Scan workflow on GitHub and read its latest run, for the page's Refresh button. Plain Python, no
Streamlit. The token is a fine-grained GitHub token for this repo only with "Actions: Read and write"; it lives in
Streamlit secrets, never in the repo or in chat."""
from __future__ import annotations

import pandas as pd
import requests

API = "https://api.github.com"
WORKFLOW = "scan.yml"
ACTIVE = ("queued", "in_progress", "waiting", "requested", "pending")


class GitHubError(Exception):
    pass


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "earnings-evaluator"}


def _explain(r) -> str:
    if r.status_code in (401, 403):
        return ("GitHub refused the token (check that it hasn't expired and has Actions: Read and write on this "
                "repo)")
    if r.status_code == 404:
        return "GitHub couldn't find the repo or the Scan workflow (check GITHUB_REPO and that scan.yml is on main)"
    return f"GitHub answered {r.status_code}"


def start(repo: str, token: str, ref: str = "main", session=requests) -> None:
    """Ask GitHub to run the Scan workflow now. Raises GitHubError with a plain reason."""
    try:
        r = session.post(f"{API}/repos/{repo}/actions/workflows/{WORKFLOW}/dispatches", headers=_headers(token),
                         json={"ref": ref, "inputs": {"force": True}}, timeout=15)
    except requests.RequestException as e:
        raise GitHubError(f"couldn't reach GitHub ({type(e).__name__})") from e
    if r.status_code != 204:
        raise GitHubError(_explain(r))


def latest_run(repo: str, token: str, session=requests) -> dict | None:
    """The newest Scan run: status ('queued', 'in_progress', 'completed'), conclusion, started (ET), url."""
    try:
        r = session.get(f"{API}/repos/{repo}/actions/workflows/{WORKFLOW}/runs", headers=_headers(token),
                        params={"per_page": 1}, timeout=15)
    except requests.RequestException as e:
        raise GitHubError(f"couldn't reach GitHub ({type(e).__name__})") from e
    if r.status_code != 200:
        raise GitHubError(_explain(r))
    runs = r.json().get("workflow_runs") or []
    if not runs:
        return None
    x = runs[0]
    return {"status": x.get("status"), "conclusion": x.get("conclusion"), "event": x.get("event"),
            "started": pd.Timestamp(x.get("run_started_at") or x.get("created_at")).tz_convert("America/New_York"),
            "url": x.get("html_url")}


def is_active(run: dict | None) -> bool:
    return bool(run) and run["status"] in ACTIVE

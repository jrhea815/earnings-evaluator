import pytest

from core import github_scan as g


class Resp:
    def __init__(self, code, data=None):
        self.status_code, self._d = code, data or {}

    def json(self):
        return self._d


class Session:
    def __init__(self, post=None, get=None):
        self.p, self.g, self.calls = post, get, []

    def post(self, url, **k):
        self.calls.append(("post", url, k))
        return self.p

    def get(self, url, **k):
        self.calls.append(("get", url, k))
        return self.g


def test_start_dispatches_the_scan_workflow_on_main():
    s = Session(post=Resp(204))
    g.start("me/repo", "tok", session=s)
    _, url, k = s.calls[0]
    assert url.endswith("/repos/me/repo/actions/workflows/scan.yml/dispatches")
    assert k["json"] == {"ref": "main", "inputs": {"force": True}} and k["headers"]["Authorization"] == "Bearer tok"


@pytest.mark.parametrize("code,word", [(401, "token"), (403, "token"), (404, "couldn't find"), (500, "500")])
def test_start_errors_are_plain(code, word):
    with pytest.raises(g.GitHubError, match=word):
        g.start("me/repo", "tok", session=Session(post=Resp(code)))


def test_latest_run():
    run = {"status": "in_progress", "conclusion": None, "event": "workflow_dispatch",
           "run_started_at": "2026-12-29T15:31:00Z", "html_url": "https://x"}
    r = g.latest_run("me/repo", "tok", session=Session(get=Resp(200, {"workflow_runs": [run]})))
    assert r["status"] == "in_progress" and r["started"].hour == 10 and g.is_active(r)
    assert g.latest_run("me/repo", "tok", session=Session(get=Resp(200, {"workflow_runs": []}))) is None
    assert not g.is_active(None) and not g.is_active(dict(r, status="completed"))

"""Run scan from the app: which files are saved, the GitHub commit calls, the lock and the scratch-folder seed."""
import json
import os
import time

import pytest

from scanner import publish


def test_tracked_files_only():
    assert publish.tracked("snapshots/20261227-0547.json.gz")
    assert publish.tracked("latest.json") and publish.tracked("scorecard.csv")
    for rel in ("cache/x.parquet", "models/direction.joblib", ".scan.lock", ".scan_settings.json", "x.tmp",
                "settings.json", "sub/a.csv"):
        assert not publish.tracked(rel), rel


def test_changes_new_modified_deleted(tmp_path):
    (tmp_path / "snapshots").mkdir()
    old = tmp_path / "snapshots" / "a.json.gz"
    old.write_bytes(b"a")
    (tmp_path / "scorecard.csv").write_text("x")
    before = publish.listing(tmp_path)
    time.sleep(0.02)
    old.unlink()
    (tmp_path / "snapshots" / "b.json.gz").write_bytes(b"b")
    (tmp_path / "scorecard.csv").write_text("y")
    os.utime(tmp_path / "scorecard.csv", (time.time() + 5, time.time() + 5))
    (tmp_path / ".scan.log").write_text("log")
    up, gone = publish.changes(before, publish.listing(tmp_path))
    assert up == ["scorecard.csv", "snapshots/b.json.gz"] and gone == ["snapshots/a.json.gz"]


def test_settings_from_secrets():
    assert publish.settings_from({}) is None
    assert publish.settings_from({"GITHUB_TOKEN": "t", "GITHUB_REPO": "noslash"}) is None
    cfg = publish.settings_from({"GITHUB_TOKEN": "t", "GITHUB_REPO": "me/repo"})
    assert cfg == {"token": "t", "repo": "me/repo", "branch": "main"}


class Resp:
    def __init__(self, code, body):
        self.status_code, self._b, self.text = code, body, json.dumps(body)

    def json(self):
        return self._b


class FakeGitHub:
    """Records calls; the first ref update fails as if scan.bat had pushed meanwhile."""
    def __init__(self, fail_first_patch=True):
        self.calls, self.fail = [], fail_first_patch

    def request(self, method, url, headers=None, timeout=None, json=None, params=None):
        self.calls.append((method, url.split("/git/")[-1], json))
        assert headers["Authorization"] == "Bearer tok"
        if url.endswith("/blobs"):
            return Resp(201, {"sha": f"blob{len(self.calls)}"})
        if "/ref/heads/" in url:
            return Resp(200, {"object": {"sha": "head1"}})
        if "/commits/" in url and method == "GET":
            return Resp(200, {"tree": {"sha": "tree1"}})
        if "/trees/" in url and method == "GET":
            return Resp(200, {"tree": [{"path": "data/snapshots/old.json.gz"}]})
        if url.endswith("/trees"):
            return Resp(201, {"sha": "tree2"})
        if url.endswith("/commits"):
            return Resp(201, {"sha": "commit1"})
        if method == "PATCH":
            if self.fail:
                self.fail = False
                return Resp(422, {"message": "Update is not a fast forward"})
            return Resp(200, {})
        return Resp(404, {})


def test_commit_files_one_commit_with_retry(tmp_path):
    (tmp_path / "latest.json").write_text("{}")
    gh = FakeGitHub()
    sha = publish.commit_files({"token": "tok", "repo": "me/repo", "branch": "main"}, tmp_path, ["latest.json"],
                               ["snapshots/old.json.gz", "snapshots/never-committed.json.gz"], "msg", session=gh)
    assert sha == "commit1"
    trees = [c[2] for c in gh.calls if c[0] == "POST" and c[1] == "trees"]
    paths = {t["path"]: t["sha"] for t in trees[-1]["tree"]}
    assert paths["data/latest.json"].startswith("blob") and paths["data/snapshots/old.json.gz"] is None
    assert "data/snapshots/never-committed.json.gz" not in paths       # only removes what the repo has
    assert sum(1 for c in gh.calls if c[0] == "PATCH") == 2


def test_commit_files_error_is_reported(tmp_path):
    (tmp_path / "latest.json").write_text("{}")

    class Denied(FakeGitHub):
        def request(self, method, url, **kw):
            return Resp(403, {"message": "Resource not accessible by personal access token"})
    with pytest.raises(publish.PublishError, match="403"):
        publish.commit_files({"token": "tok", "repo": "me/repo", "branch": "main"}, tmp_path, ["latest.json"], [],
                             "m", session=Denied())


def test_scanner_removes_lock_and_skips_publish_without_secrets(tmp_path, monkeypatch, capsys):
    from scanner import run
    lock = tmp_path / ".scan.lock"
    lock.write_text("1")
    monkeypatch.setattr(run, "_scan", lambda a, d: 0)
    monkeypatch.setattr(run, "local_secrets", lambda: {})
    assert run.main(["--data-dir", str(tmp_path), "--lock-file", str(lock), "--publish"]) == 0
    assert not lock.exists()
    assert "Not saved to GitHub" in capsys.readouterr().out


def test_scanner_lock_removed_even_on_crash(tmp_path, monkeypatch):
    from scanner import run
    lock = tmp_path / ".scan.lock"
    lock.write_text("1")

    def boom(a, d):
        raise RuntimeError("x")
    monkeypatch.setattr(run, "_scan", boom)
    with pytest.raises(RuntimeError):
        run.main(["--data-dir", str(tmp_path), "--lock-file", str(lock)])
    assert not lock.exists()


def test_settings_file_option(tmp_path):
    from scanner import run
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"days_ahead": 5, "timing_on": False, "unknown": 1}))
    s = run.load_settings(str(p))
    assert s.days_ahead == 5 and s.timing_on is False


def test_seed_and_running(tmp_path):
    from ui import scan
    src, dst = tmp_path / "repo", tmp_path / "scratch"
    (src / "cache").mkdir(parents=True)
    (src / "cache" / "big.parquet").write_text("x")
    (src / "scorecard.csv").write_text("repo")
    (src / ".scan.log").write_text("x")
    dst.mkdir()
    (dst / "iv_history.csv").write_text("scratch only")
    scan.seed(src, dst)
    assert (dst / "scorecard.csv").read_text() == "repo" and (dst / "iv_history.csv").exists()
    assert not (dst / "cache").exists() and not (dst / ".scan.log").exists()
    (dst / "scorecard.csv").write_text("newer in scratch")
    os.utime(dst / "scorecard.csv", (time.time() + 60, time.time() + 60))
    scan.seed(src, dst)
    assert (dst / "scorecard.csv").read_text() == "newer in scratch"
    assert scan.running(dst) is None
    (dst / ".scan.lock").write_text(str(time.time()))
    assert scan.running(dst) is not None
    (dst / ".scan.lock").write_text(str(time.time() - 3600))
    assert scan.running(dst) is None and not (dst / ".scan.lock").exists()



def test_scan_window_capped_at_two_months():
    from core.settings import MAX_DAYS_AHEAD
    from scanner.run import clamp_days
    assert MAX_DAYS_AHEAD == 42
    assert clamp_days(300) == 42 and clamp_days(42) == 42 and clamp_days(5) == 5 and clamp_days(0) == 1


def test_scan_problem_headline():
    from ui.scan import scan_problem
    ok = "  [1/2] AAA  no past reports\n  [2/2] BBB  HTTPError 404\nDone in 40s\n"
    assert scan_problem(ok) is None and scan_problem("") is None
    assert scan_problem(ok + "Not saved to GitHub: set GITHUB_TOKEN").startswith("Not saved")
    crash = "Calendar for 3 trading days:\nTraceback (most recent call last):\nKeyError: 'x'\n"
    assert scan_problem(crash) == "KeyError: 'x'"
    assert scan_problem("Calendar for 3 trading days:\n  [1/9] AAA ok\n") == "the scan ended without finishing"


@pytest.mark.skipif(os.name == "nt", reason="process probing is only used on Linux/macOS")
def test_killed_scan_releases_lock(tmp_path):
    import subprocess
    import sys
    from ui import scan
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    (tmp_path / ".scan.lock").write_text(f"{time.time()} {proc.pid}")
    assert scan.running(tmp_path) is None and not (tmp_path / ".scan.lock").exists()
    assert "Scan stopped" in (tmp_path / ".scan.log").read_text()

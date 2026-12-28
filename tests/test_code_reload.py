import os
import sys
import time

from ui import code_reload


def test_changed_module_is_dropped(tmp_path, monkeypatch):
    pkg = code_reload.ROOT / "core"
    f = pkg / "_reload_probe.py"
    f.write_text("X = 1\n")
    saved = dict(sys.modules)
    try:
        monkeypatch.setattr(sys, code_reload._STAMPS, {}, raising=False)
        import core._reload_probe as probe
        assert probe.X == 1
        assert code_reload.refresh() == []            # not stamped yet: nothing to compare
        code_reload.stamp()
        assert code_reload.refresh() == []            # unchanged
        f.write_text("X = 2\n")
        later = time.time() + 5
        os.utime(f, (later, later))
        changed = code_reload.refresh()
        assert "core._reload_probe" in changed
        assert "core._reload_probe" not in sys.modules and "core.ranking" not in sys.modules
        import core._reload_probe as probe2
        assert probe2.X == 2
    finally:
        f.unlink(missing_ok=True)
        sys.modules.pop("core._reload_probe", None)
        sys.modules.update({k: v for k, v in saved.items() if k != "core._reload_probe"})

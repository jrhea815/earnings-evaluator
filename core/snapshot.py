"""Compact, timestamped scan snapshots in data/snapshots/*.json.gz, plus a pointer to the latest one."""
from __future__ import annotations

import datetime as dt
import gzip
import json
import math
import os
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(os.environ.get("EE_DATA_DIR") or Path(__file__).resolve().parents[1] / "data")   # env: tests
SNAP_DIR = DATA_DIR / "snapshots"
LATEST = DATA_DIR / "latest.json"
KEEP = 15
SCHEMA = 1


def jsonable(x, digits: int = 5):
    """Plain JSON types; floats rounded to `digits` significant digits; NaN -> None; inf -> "inf"."""
    if isinstance(x, dict):
        return {str(k): jsonable(v, digits) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [jsonable(v, digits) for v in x]
    if isinstance(x, np.ndarray):
        return [jsonable(v, digits) for v in x.tolist()]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        x = float(x)
        if math.isnan(x):
            return None
        if math.isinf(x):
            return "inf" if x > 0 else "-inf"
        return float(f"{x:.{digits}g}")
    if isinstance(x, (pd.Timestamp, dt.datetime, dt.date)):
        return x.isoformat()
    if isinstance(x, pd.DataFrame):
        return jsonable(x.to_dict("records"), digits)
    if x is None or isinstance(x, str):
        return x
    try:
        if pd.isna(x):
            return None
    except (TypeError, ValueError):
        pass
    return str(x)


def _restore(x):
    if isinstance(x, dict):
        return {k: _restore(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_restore(v) for v in x]
    if x == "inf":
        return float("inf")
    if x == "-inf":
        return float("-inf")
    return x


def write(snapshot: dict, created: pd.Timestamp, data_dir: Path | None = None) -> Path:
    data_dir = Path(data_dir) if data_dir else DATA_DIR
    snap_dir = data_dir / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    name = f"{pd.Timestamp(created):%Y%m%d-%H%M}.json.gz"
    path = snap_dir / name
    snapshot = {"schema": SCHEMA, **snapshot}
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(jsonable(snapshot), f, separators=(",", ":"))
    (data_dir / "latest.json").write_text(json.dumps({"file": f"snapshots/{name}",
                                                      "created": pd.Timestamp(created).isoformat()}), encoding="utf-8")
    prune(snap_dir)
    return path


def prune(snap_dir: Path, keep: int = KEEP) -> None:
    files = sorted(snap_dir.glob("*.json.gz"))
    for f in files[:-keep]:
        f.unlink()


def read(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return _restore(json.load(f))


def latest(data_dir: Path | None = None) -> tuple[dict | None, str]:
    """(snapshot, message). Never raises: a missing or broken snapshot comes back as (None, why)."""
    data_dir = Path(data_dir) if data_dir else DATA_DIR
    try:
        ptr = json.loads((data_dir / "latest.json").read_text(encoding="utf-8"))
        return read(data_dir / ptr["file"]), ""
    except FileNotFoundError:
        files = sorted((data_dir / "snapshots").glob("*.json.gz")) if (data_dir / "snapshots").exists() else []
        if not files:
            return None, "No snapshot yet. Run `python -m scanner.run` (or scan.bat) on your PC."
        try:
            return read(files[-1]), ""
        except Exception as e:
            return None, f"The latest snapshot could not be read ({type(e).__name__})."
    except Exception as e:
        return None, f"The latest snapshot could not be read ({type(e).__name__})."


def list_snapshots(data_dir: Path | None = None) -> list[Path]:
    data_dir = Path(data_dir) if data_dir else DATA_DIR
    d = data_dir / "snapshots"
    return sorted(d.glob("*.json.gz")) if d.exists() else []

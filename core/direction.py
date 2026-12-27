"""Direction model: will the earnings reaction be UP, DOWN or FLAT (inside +/- band x the stock's own average past
move)? Trained on historical stock reactions (no option prices needed), tested walk-forward, cached to data/models.

Leakage rules: every feature uses only data available at the last close before the news; the band uses only prior
reactions; the walk-forward test trains on earlier years and scores later ones.
Display-only unless the walk-forward test beats the baseline (class frequencies), with a bootstrap check.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

CLASSES = ["down", "flat", "up"]
BAND_MULT = 0.5
MIN_PRIOR = 4
FEATURES = ["n_prior", "prior_mean_abs", "prior_mean_signed", "prior_up_share", "prior_last", "prior_max_abs",
            "prior_gap_abs", "runup5", "runup10", "runup20", "rel5", "rel10", "rel20", "rv20", "rv60", "rv_ratio",
            "spy_ret20", "spy_rv20", "vix", "vix_chg5", "off_high", "eps_last_surprise", "eps_mean_surprise4",
            "eps_beat_streak", "month", "before_open"]
MODEL_DIR = Path(__file__).resolve().parents[1] / "data" / "models"


# ---------------------------------------------------------------- features
def _ret(c: pd.Series, n: int) -> float:
    return float((c.iloc[-1] / c.iloc[-1 - n] - 1) * 100) if len(c) > n else float("nan")


def _rv(c: pd.Series, n: int) -> float:
    r = np.log(c / c.shift(1)).dropna().iloc[-n:]
    return float(r.std(ddof=1) * math.sqrt(252) * 100) if len(r) >= max(10, n // 2) else float("nan")


def event_features(prices: pd.DataFrame, prior: pd.DataFrame, base_date, session: str, report_date,
                   eps: pd.DataFrame | None, spy: pd.Series | None, vix: pd.Series | None) -> dict:
    """Features as of the close of `base_date` (the last close before the news).

    prior: earlier build_history rows (move, gap), oldest first, all before this report.
    """
    base = pd.Timestamp(base_date)
    c = prices["Close"][prices.index <= base]
    pm = prior["move"].to_numpy(float)[-8:] if len(prior) else np.array([])
    pg = prior["gap"].to_numpy(float)[-8:] if len(prior) and "gap" in prior else np.array([])
    f = {
        "n_prior": float(len(prior)),
        "prior_mean_abs": float(np.abs(pm).mean()) if len(pm) else np.nan,
        "prior_mean_signed": float(pm.mean()) if len(pm) else np.nan,
        "prior_up_share": float((pm > 0).mean()) if len(pm) else np.nan,
        "prior_last": float(pm[-1]) if len(pm) else np.nan,
        "prior_max_abs": float(np.abs(pm).max()) if len(pm) else np.nan,
        "prior_gap_abs": float(np.nanmean(np.abs(pg))) if len(pg) and not np.all(np.isnan(pg)) else np.nan,
        "runup5": _ret(c, 5), "runup10": _ret(c, 10), "runup20": _ret(c, 20),
        "rv20": _rv(c, 20), "rv60": _rv(c, 60),
        "off_high": float((c.iloc[-1] / c.iloc[-252:].max() - 1) * 100) if len(c) >= 20 else np.nan,
        "month": float(pd.Timestamp(report_date).month),
        "before_open": 1.0 if session == "before open" else 0.0,
    }
    f["rv_ratio"] = f["rv20"] / f["rv60"] if f["rv60"] and not math.isnan(f["rv60"]) and f["rv60"] > 0 else np.nan
    if spy is not None and len(spy):
        s = spy[spy.index <= base]
        f.update(spy_ret20=_ret(s, 20), spy_rv20=_rv(s, 20),
                 rel5=f["runup5"] - _ret(s, 5), rel10=f["runup10"] - _ret(s, 10), rel20=f["runup20"] - _ret(s, 20))
    else:
        f.update(spy_ret20=np.nan, spy_rv20=np.nan, rel5=np.nan, rel10=np.nan, rel20=np.nan)
    if vix is not None and len(vix):
        v = vix[vix.index <= base]
        f.update(vix=float(v.iloc[-1]) if len(v) else np.nan,
                 vix_chg5=float(v.iloc[-1] - v.iloc[-6]) if len(v) > 5 else np.nan)
    else:
        f.update(vix=np.nan, vix_chg5=np.nan)
    f.update(_eps_features(eps, report_date))
    return f


def _eps_features(eps: pd.DataFrame | None, report_date) -> dict:
    out = {"eps_last_surprise": np.nan, "eps_mean_surprise4": np.nan, "eps_beat_streak": np.nan}
    if eps is None or len(eps) == 0 or "Surprise(%)" not in eps:
        return out
    e = eps[pd.DatetimeIndex(eps.index).normalize() < pd.Timestamp(report_date).normalize()].sort_index()
    sur = pd.to_numeric(e["Surprise(%)"], errors="coerce").dropna()
    if sur.empty:
        return out
    streak = 0
    for v in sur.iloc[::-1]:
        if v > 0:
            streak += 1
        else:
            break
    out.update(eps_last_surprise=float(sur.iloc[-1]), eps_mean_surprise4=float(sur.iloc[-4:].mean()),
               eps_beat_streak=float(streak))
    return out


def label(move: float, prior_mean_abs: float, mult: float = BAND_MULT) -> str | None:
    if prior_mean_abs is None or math.isnan(prior_mean_abs) or math.isnan(move):
        return None
    band = mult * prior_mean_abs
    return "up" if move > band else "down" if move < -band else "flat"


def ticker_events(ticker: str, hist: pd.DataFrame, prices: pd.DataFrame, eps, spy, vix) -> list[dict]:
    """One training row per past report with at least MIN_PRIOR earlier reactions."""
    rows = []
    hist = hist.sort_values("date").reset_index(drop=True)
    for i in range(MIN_PRIOR, len(hist)):
        r = hist.iloc[i]
        prior = hist.iloc[:i]
        f = event_features(prices, prior, r["base_date"], r["session"], r["date"], eps, spy, vix)
        y = label(float(r["move"]), f["prior_mean_abs"])
        if y is None:
            continue
        rows.append({"ticker": ticker, "date": pd.Timestamp(r["date"]), "move": float(r["move"]), "y": y, **f})
    return rows


# ---------------------------------------------------------------- model and walk-forward test
def make_model(seed: int = 7):
    from sklearn.ensemble import HistGradientBoostingClassifier
    return HistGradientBoostingClassifier(learning_rate=0.05, max_iter=250, max_leaf_nodes=15, min_samples_leaf=40,
                                          l2_regularization=1.0, early_stopping=False, random_state=seed)


def _proba(model, X) -> np.ndarray:
    """Probabilities in CLASSES order even if a class was missing from training."""
    p = model.predict_proba(X)
    out = np.full((len(X), len(CLASSES)), 1e-6)
    for j, c in enumerate(model.classes_):
        out[:, CLASSES.index(c)] = p[:, j]
    return out / out.sum(axis=1, keepdims=True)


def _logloss(y_idx: np.ndarray, P: np.ndarray) -> np.ndarray:
    return -np.log(np.clip(P[np.arange(len(y_idx)), y_idx], 1e-9, 1))


def walk_forward(df: pd.DataFrame, first_test_year: int = 2019, seed: int = 7, n_boot: int = 500) -> dict:
    """Train on years before Y, test on Y, for each Y. Compare with class-frequency baseline."""
    from sklearn.metrics import roc_auc_score
    df = df.sort_values("date").reset_index(drop=True)
    years = sorted(y for y in df["date"].dt.year.unique() if y >= first_test_year)
    folds, all_y, all_pm, all_pb = [], [], [], []
    for Y in years:
        tr, te = df[df["date"].dt.year < Y], df[df["date"].dt.year == Y]
        if len(tr) < 300 or len(te) < 30:
            continue
        model = make_model(seed).fit(tr[FEATURES], tr["y"])
        pm = _proba(model, te[FEATURES])
        freq = tr["y"].value_counts(normalize=True)
        pb = np.tile([freq.get(c, 1e-6) for c in CLASSES], (len(te), 1))
        yi = te["y"].map(CLASSES.index).to_numpy()
        lm, lb = _logloss(yi, pm).mean(), _logloss(yi, pb).mean()
        folds.append({"year": int(Y), "n_train": len(tr), "n_test": len(te), "logloss_model": float(lm),
                      "logloss_baseline": float(lb), "improvement": float(lb - lm),
                      "accuracy": float((pm.argmax(1) == yi).mean()),
                      "baseline_accuracy": float((pb.argmax(1) == yi).mean())})
        all_y.append(yi), all_pm.append(pm), all_pb.append(pb)
    if not folds:
        return {"status": "not enough data", "folds": [], "passes": False}
    y, pm, pb = np.concatenate(all_y), np.vstack(all_pm), np.vstack(all_pb)
    diff = _logloss(y, pb) - _logloss(y, pm)                     # > 0 = model better
    rng = np.random.default_rng(seed)
    boots = np.array([diff[rng.integers(0, len(diff), len(diff))].mean() for _ in range(n_boot)])
    lo, hi = np.percentile(boots, [5, 95])
    flat = (y == CLASSES.index("flat")).astype(int)
    moved = y != CLASSES.index("flat")
    up = (y[moved] == CLASSES.index("up")).astype(int)

    def auc(t, s):
        return float(roc_auc_score(t, s)) if 0 < t.sum() < len(t) else float("nan")
    p_up_given_move = pm[moved, 2] / np.clip(pm[moved, 0] + pm[moved, 2], 1e-9, None)
    rep = {
        "status": "ok", "folds": folds, "n_test": int(len(y)),
        "logloss_model": float(_logloss(y, pm).mean()), "logloss_baseline": float(_logloss(y, pb).mean()),
        "improvement": float(diff.mean()), "improvement_ci90": [float(lo), float(hi)],
        "skill_pct": float(diff.mean() / _logloss(y, pb).mean() * 100),
        "folds_improved": int(sum(f["improvement"] > 0 for f in folds)), "n_folds": len(folds),
        "auc_flat_vs_move": auc(flat, pm[:, 1]), "auc_up_vs_down": auc(up, p_up_given_move),
        "accuracy": float((pm.argmax(1) == y).mean()), "baseline_accuracy": float((pb.argmax(1) == y).mean()),
        "calibration": _calibration(y, pm), "class_share": {c: float((y == i).mean()) for i, c in enumerate(CLASSES)},
    }
    rep["passes"] = bool(rep["improvement"] > 0 and lo > 0 and rep["folds_improved"] * 2 >= rep["n_folds"])
    return rep


def _calibration(y, P, bins=(0, .2, .3, .4, .5, .6, 1.0)) -> dict:
    out = {}
    for j, c in enumerate(CLASSES):
        rows = []
        for a, b in zip(bins[:-1], bins[1:]):
            m = (P[:, j] >= a) & (P[:, j] < b)
            if m.sum() >= 20:
                rows.append({"bin": f"{a:.0%}-{b:.0%}", "n": int(m.sum()), "predicted": float(P[m, j].mean()),
                             "actual": float((y[m] == j).mean())})
        out[c] = rows
    return out


# ---------------------------------------------------------------- save / load / predict
def save(model, report: dict, meta: dict, model_dir: Path | None = None) -> None:
    import joblib
    d = Path(model_dir) if model_dir else MODEL_DIR
    d.mkdir(parents=True, exist_ok=True)
    joblib.dump({"model": model, "features": FEATURES, "classes": CLASSES, "meta": meta}, d / "direction.joblib")
    (d / "direction_report.json").write_text(json.dumps({"meta": meta, "report": report}, default=str, indent=1),
                                             encoding="utf-8")


def load(model_dir: Path | None = None) -> dict | None:
    d = Path(model_dir) if model_dir else MODEL_DIR
    try:
        import joblib
        bundle = joblib.load(d / "direction.joblib")
        bundle["report"] = json.loads((d / "direction_report.json").read_text(encoding="utf-8"))["report"]
        return bundle
    except Exception:
        return None


def predict_for_ticker(bundle: dict | None, work: dict, context: dict, as_of) -> dict:
    """P(down/flat/up) for the upcoming report, from data up to the last close we have."""
    if not bundle:
        return {"status": "no model"}
    hist, rep = work["hist"], work["rep"]
    if len(hist) < MIN_PRIOR:
        return {"status": f"needs {MIN_PRIOR}+ past reactions"}
    base = min(pd.Timestamp(as_of), rep["enter_by"].tz_localize(None).normalize())
    f = event_features(work["prices"], hist.sort_values("date"), base, rep["assumed_session"], rep["report_date"],
                       work.get("eps"), context.get("spy_close"), context.get("vix_close"))
    X = pd.DataFrame([f])[bundle["features"]]
    p = _proba(bundle["model"], X)[0]
    rep_ = bundle.get("report", {})
    return {"status": "ok", "p_down": float(p[0]), "p_flat": float(p[1]), "p_up": float(p[2]),
            "band_pct": BAND_MULT * f["prior_mean_abs"], "passes": bool(rep_.get("passes", False)),
            "trained_at": bundle["meta"].get("trained_at"), "skill_pct": rep_.get("skill_pct")}

"""Expected-move model layer: seven distributions fit by maximum likelihood, ranked by AIC / AICc / BIC,
blended by Akaike weight and simulated from a fixed seed. Moves are signed percentages (5.2 = +5.2%)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import stats
from scipy.optimize import minimize
from scipy.special import expit, logsumexp

LOG_HALF = math.log(0.5)


@dataclass
class Fit:
    name: str
    k: int
    params: dict
    loglik: float
    sampler: object = field(repr=False, default=None)    # (rng, n) -> array
    pdf: object = field(repr=False, default=None)        # (x array) -> density


def _best(nll, starts, bounds=None):
    best = None
    for x0 in starts:
        try:
            res = minimize(nll, x0, method="L-BFGS-B" if bounds else "Nelder-Mead", bounds=bounds,
                           options={"maxiter": 4000})
        except Exception:
            continue
        if np.isfinite(res.fun) and (best is None or res.fun < best.fun):
            best = res
    return best


# ---------------------------------------------------------------- the seven models
def fit_normal(x):
    mu, s = float(x.mean()), float(x.std(ddof=0)) or 1e-6
    ll = float(stats.norm.logpdf(x, mu, s).sum())
    return Fit("Normal", 2, {"mu": mu, "sigma": s}, ll,
               lambda rng, n: rng.normal(mu, s, n), lambda g: stats.norm.pdf(g, mu, s))


def fit_normal0(x):
    s = float(np.sqrt((x ** 2).mean())) or 1e-6
    ll = float(stats.norm.logpdf(x, 0, s).sum())
    return Fit("Normal, zero mean", 1, {"sigma": s}, ll,
               lambda rng, n: rng.normal(0, s, n), lambda g: stats.norm.pdf(g, 0, s))


def fit_laplace(x):
    mu = float(np.median(x))
    b = float(np.abs(x - mu).mean()) or 1e-6
    ll = float(stats.laplace.logpdf(x, mu, b).sum())
    return Fit("Laplace", 2, {"mu": mu, "b": b}, ll,
               lambda rng, n: rng.laplace(mu, b, n), lambda g: stats.laplace.pdf(g, mu, b))


def fit_student_t(x):
    sd = float(x.std(ddof=0)) or 1.0
    nll = lambda p: -stats.t.logpdf(x, df=math.exp(p[2]), loc=p[0], scale=math.exp(p[1])).sum()
    bounds = [(None, None), (math.log(sd) - 6, math.log(sd) + 3), (math.log(2.0), math.log(200.0))]
    res = _best(nll, [[float(np.median(x)), math.log(sd * f), math.log(nu)] for f in (0.6, 1.0) for nu in (3, 10, 50)],
                bounds)
    mu, s, nu = res.x[0], math.exp(res.x[1]), math.exp(res.x[2])
    return Fit("Student-t", 3, {"mu": mu, "scale": s, "df": nu}, -float(res.fun),
               lambda rng, n: mu + s * rng.standard_t(nu, n), lambda g: stats.t.pdf(g, nu, mu, s))


def fit_skew_normal(x):
    sd = float(x.std(ddof=0)) or 1.0
    nll = lambda p: -stats.skewnorm.logpdf(x, p[0], loc=p[1], scale=math.exp(p[2])).sum()
    bounds = [(-30, 30), (None, None), (math.log(sd) - 6, math.log(sd) + 3)]
    res = _best(nll, [[a, c, math.log(sd * g)] for a in (-4, -1, 0, 1, 4)
                      for c, g in ((float(x.mean()), 1.0), (float(np.median(x)), 1.3))], bounds)
    a, loc, sc = res.x[0], res.x[1], math.exp(res.x[2])
    return Fit("Skew-normal", 3, {"alpha": a, "loc": loc, "scale": sc}, -float(res.fun),
               lambda rng, n: stats.skewnorm.rvs(a, loc, sc, size=n, random_state=rng),
               lambda g: stats.skewnorm.pdf(g, a, loc, sc))


def _mix_logpdf(x, p, up, down, s):
    return logsumexp(np.vstack([math.log(max(p, 1e-12)) + stats.norm.logpdf(x, up, s),
                                math.log(max(1 - p, 1e-12)) + stats.norm.logpdf(x, -down, s)]), axis=0)


def fit_bimodal_sym(x):
    sd = float(x.std(ddof=0)) or 1.0
    nll = lambda p: -_mix_logpdf(x, 0.5, p[0], p[0], math.exp(p[1])).sum()
    bounds = [(0, None), (math.log(sd) - 6, math.log(sd) + 3)]
    res = _best(nll, [[sd * f, math.log(sd * g)] for f in (0.3, 0.8, 1.2) for g in (0.3, 0.7)], bounds)
    m, s = res.x[0], math.exp(res.x[1])

    def sample(rng, n):
        return np.where(rng.random(n) < 0.5, 1, -1) * m + rng.normal(0, s, n)
    return Fit("Bimodal symmetric", 2, {"m": m, "sigma": s}, -float(res.fun), sample,
               lambda g: 0.5 * stats.norm.pdf(g, m, s) + 0.5 * stats.norm.pdf(g, -m, s))


def fit_bimodal_asym(x):
    sd = float(x.std(ddof=0)) or 1.0
    nll = lambda p: -_mix_logpdf(x, expit(p[3]), p[0], p[1], math.exp(p[2])).sum()
    bounds = [(0, None), (0, None), (math.log(sd) - 6, math.log(sd) + 3), (-6, 6)]
    starts = [[sd * u, sd * d, math.log(sd * g), lp] for u, d in ((0.8, 0.8), (1.2, 0.5), (0.5, 1.2))
              for g in (0.3, 0.7) for lp in (-1, 0, 1)]
    res = _best(nll, starts, bounds)
    up, down, s, p = res.x[0], res.x[1], math.exp(res.x[2]), float(expit(res.x[3]))

    def sample(rng, n):
        return np.where(rng.random(n) < p, up, -down) + rng.normal(0, s, n)
    return Fit("Bimodal asymmetric", 4, {"p_up": p, "up": up, "down": down, "sigma": s}, -float(res.fun), sample,
               lambda g: p * stats.norm.pdf(g, up, s) + (1 - p) * stats.norm.pdf(g, -down, s))


# (fitter, number of parameters k)
FITTERS = [(fit_normal, 2), (fit_normal0, 1), (fit_laplace, 2), (fit_student_t, 3), (fit_skew_normal, 3),
           (fit_bimodal_sym, 2), (fit_bimodal_asym, 4)]


# ---------------------------------------------------------------- criteria and weights
def criteria(loglik: float, k: int, n: int) -> dict:
    aic = 2 * k - 2 * loglik
    return {"AIC": aic, "AICc": aic + 2 * k * (k + 1) / (n - k - 1), "BIC": k * math.log(n) - 2 * loglik}


def fit_all(moves, criterion: str = "AICc") -> tuple[list[Fit], list[dict]]:
    """Fit every model that n > k + 1 allows; rows sorted best first with Δ and weight."""
    x = np.asarray(moves, dtype=float)
    n = len(x)
    fits, rows = [], []
    for fitter, k in FITTERS:
        if n <= k + 1:
            continue
        try:
            f = fitter(x)
        except Exception:
            continue
        if not np.isfinite(f.loglik):
            continue
        fits.append(f)
        rows.append({"model": f.name, "k": f.k, "loglik": f.loglik, **criteria(f.loglik, f.k, n), "params": f.params})
    if not rows:
        return [], []
    best = min(r[criterion] for r in rows)
    for r in rows:
        r["delta"] = r[criterion] - best
    w = np.exp(-0.5 * np.array([r["delta"] for r in rows]))
    w /= w.sum()
    for r, wi in zip(rows, w):
        r["weight"] = float(wi)
    order = np.argsort([r[criterion] for r in rows])
    return [fits[i] for i in order], [rows[i] for i in order]


def simulate(fits: list[Fit], rows: list[dict], n: int, seed: int) -> np.ndarray:
    """Draw n moves from the weight-blended models (multinomial allocation, fixed seed)."""
    rng = np.random.default_rng(seed)
    counts = rng.multinomial(n, [r["weight"] for r in rows])
    parts = [f.sampler(rng, c) for f, c in zip(fits, counts) if c > 0]
    sims = np.concatenate(parts) if parts else np.array([])
    rng.shuffle(sims)
    return sims


# ---------------------------------------------------------------- seasonal test
def seasonal_test(moves, sameq_mask, criterion: str = "AICc", min_sameq: int = 3) -> dict:
    """One shared zero-centered Laplace scale vs. a separate scale for this quarter, same criterion."""
    x = np.asarray(moves, dtype=float)
    m = np.asarray(sameq_mask, dtype=bool)
    out = {"run": False, "supported": False, "scale": 1.0, "reason": ""}
    if m.sum() < min_sameq or (~m).sum() < 2:
        out["reason"] = f"needs at least {min_sameq} same-quarter and 2 other reports"
        return out
    n = len(x)
    b_all = max(float(np.abs(x).mean()), 1e-9)
    b_sq, b_ot = max(float(np.abs(x[m]).mean()), 1e-9), max(float(np.abs(x[~m]).mean()), 1e-9)
    ll_shared = float(stats.laplace.logpdf(x, 0, b_all).sum())
    ll_sep = float(stats.laplace.logpdf(x[m], 0, b_sq).sum() + stats.laplace.logpdf(x[~m], 0, b_ot).sum())
    c_shared, c_sep = criteria(ll_shared, 1, n)[criterion], criteria(ll_sep, 2, n)[criterion]
    supported = c_sep < c_shared
    out.update(run=True, supported=supported, b_shared=b_all, b_sameq=b_sq, b_other=b_ot,
               delta=c_shared - c_sep, scale=b_sq / b_all if supported else 1.0,
               reason=("this quarter's moves are reliably different in size" if supported
                       else "the same-quarter pattern isn't supported by the data"))
    return out


# ---------------------------------------------------------------- one-call summary
def expected_move(moves, sameq_mask=None, implied_abs_move_pct: float | None = None, criterion: str = "AICc",
                  n_sims: int = 20_000, seed: int = 7, min_moves: int = 8) -> dict:
    """Everything the app shows about the model layer for one ticker."""
    x = np.asarray(moves, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < min_moves:
        return {"status": "not enough history", "n": n, "table": [], "sims": np.array([])}
    fits, rows = fit_all(x, criterion)
    if not fits:
        return {"status": "fit failed", "n": n, "table": [], "sims": np.array([])}
    sims = simulate(fits, rows, n_sims, seed)
    seas = seasonal_test(x, sameq_mask if sameq_mask is not None else np.zeros(n, bool), criterion)
    sims = sims * seas["scale"]
    imp = implied_abs_move_pct
    return {
        "status": "ok", "n": n, "criterion": criterion, "table": rows, "fits": fits, "sims": sims,
        "best": rows[0]["model"], "lead": rows[1]["delta"] if len(rows) > 1 else float("inf"),
        "expected_abs": float(np.abs(sims).mean()),
        "p_up": float((sims > 0).mean()),
        "p_exceed": float((np.abs(sims) > imp).mean()) if imp and np.isfinite(imp) else float("nan"),
        "seasonal": seas,
    }

import numpy as np
import pytest

from core.models import criteria, expected_move, fit_all, seasonal_test


def test_aicc_picks_bimodal_on_bimodal_data():
    rng = np.random.default_rng(11)
    x = np.where(rng.random(200) < 0.5, 9.0, -9.0) + rng.normal(0, 2.0, 200)
    _, rows = fit_all(x, "AICc")
    assert rows[0]["model"].startswith("Bimodal")


def test_aicc_picks_non_bimodal_on_laplace_data():
    rng = np.random.default_rng(11)
    x = rng.laplace(0, 5.0, 200)
    _, rows = fit_all(x, "AICc")
    assert not rows[0]["model"].startswith("Bimodal")


def test_weights_and_criteria():
    rng = np.random.default_rng(3)
    _, rows = fit_all(rng.normal(1, 6, 40), "AICc")
    assert sum(r["weight"] for r in rows) == pytest.approx(1.0)
    assert rows[0]["delta"] == 0
    c = criteria(-100.0, 3, 30)
    assert c["AIC"] == pytest.approx(206)
    assert c["AICc"] == pytest.approx(206 + 24 / 26)
    assert c["BIC"] == pytest.approx(3 * np.log(30) + 200)


def test_models_skipped_unless_n_greater_than_k_plus_1():
    _, rows = fit_all([1.0, -2.0, 3.0, -4.0, 5.0], "AICc")      # n = 5: the 4-parameter model needs n > 5
    assert "Bimodal asymmetric" not in {r["model"] for r in rows}
    assert "Student-t" in {r["model"] for r in rows}


def test_not_enough_history():
    out = expected_move([5, -3, 8, -2, 4, 6, -7])
    assert out["status"] == "not enough history" and out["table"] == []


def test_expected_move_outputs_and_seed():
    moves = [5.2, 16.4, -0.9, 8.0, 8.1, 3.7, -7.8, -17.7, 6.5, -4.2, 11.0, -9.3]
    a = expected_move(moves, implied_abs_move_pct=11.6)
    b = expected_move(moves, implied_abs_move_pct=11.6)
    assert a["status"] == "ok" and len(a["sims"]) == 20_000
    assert a["expected_abs"] == b["expected_abs"]                     # fixed seed
    assert 0 < a["p_exceed"] < 1 and 0 < a["p_up"] < 1
    assert a["expected_abs"] == pytest.approx(np.mean(np.abs(moves)), rel=0.35)


def test_seasonal_scale_only_when_supported():
    rng = np.random.default_rng(5)
    other = rng.laplace(0, 3, 30)
    sameq = rng.laplace(0, 15, 8)
    x = np.concatenate([other, sameq])
    mask = np.r_[np.zeros(30, bool), np.ones(8, bool)]
    s = seasonal_test(x, mask)
    assert s["supported"] and s["scale"] > 1
    flat = rng.laplace(0, 5, 38)
    s2 = seasonal_test(flat, mask)
    assert not s2["supported"] and s2["scale"] == 1.0

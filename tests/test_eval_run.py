import os
from evals import run_eval, gate

DATASET = os.path.join(os.path.dirname(os.path.dirname(__file__)), "evals", "dataset", "samples")


def test_run_eval_aggregate():
    r = run_eval.run(DATASET)
    agg = r["aggregate"]
    assert agg["sample_count"] >= 1
    assert 0.0 <= agg["Acceptance@10"] <= 1.0
    assert agg["Recall@10"] >= 0.5


def test_gate_pass_and_fail():
    good = {"Acceptance@10": 0.4, "Recall@10": 0.5, "UsefulClipsPerHour": 3.0, "BoundaryDelta": 5.0}
    bad = {"Acceptance@10": 0.1, "Recall@10": 0.2, "UsefulClipsPerHour": 1.0, "BoundaryDelta": 20.0}
    assert gate.evaluate(good)["passed"] is True
    res = gate.evaluate(bad)
    assert res["passed"] is False and res["failures"]

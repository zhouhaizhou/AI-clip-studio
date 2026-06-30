from evals import scoring

AI = [{"start_ms": 0, "end_ms": 30000}, {"start_ms": 60000, "end_ms": 90000},
      {"start_ms": 200000, "end_ms": 230000}]
HUMAN = [{"start_ms": 2000, "end_ms": 31000}, {"start_ms": 61000, "end_ms": 89000}]


def test_iou():
    assert scoring.iou({"start_ms": 0, "end_ms": 100}, {"start_ms": 50, "end_ms": 150}) > 0.3
    assert scoring.iou({"start_ms": 0, "end_ms": 100}, {"start_ms": 200, "end_ms": 300}) == 0.0


def test_match_and_metrics():
    m = scoring.match(AI, HUMAN, thr=0.3)
    assert len(m) == 2
    assert abs(scoring.acceptance_at_k(AI, HUMAN, k=10) - (2 / 3)) < 1e-6
    assert scoring.recall_at_k(AI, HUMAN, k=10) == 1.0
    assert scoring.boundary_delta(AI, HUMAN) <= 2.0


def test_useful_per_hour():
    assert abs(scoring.useful_clips_per_hour(3, 3600) - 3.0) < 1e-6
    assert scoring.useful_clips_per_hour(0, 0) == 0.0

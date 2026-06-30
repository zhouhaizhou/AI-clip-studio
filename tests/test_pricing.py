from app.core import pricing


def test_cost_opus():
    c = pricing.cost("claude-opus-4-8", 1_000_000, 1_000_000)
    assert abs(c - (5.0 + 25.0)) < 1e-6


def test_cost_none_tokens():
    assert pricing.cost("claude-opus-4-8", None, None) == 0.0


def test_cost_unknown_model():
    assert pricing.cost("nope", 1000, 1000) == 0.0

def _se(x):
    if isinstance(x, dict):
        return x["start_ms"], x["end_ms"]
    return x.start_ms, x.end_ms


def iou(a, b) -> float:
    a0, a1 = _se(a)
    b0, b1 = _se(b)
    inter = max(0, min(a1, b1) - max(a0, b0))
    union = (a1 - a0) + (b1 - b0) - inter
    return inter / union if union > 0 else 0.0


def match(ai: list, human: list, thr: float = 0.3):
    pairs = []
    for i, a in enumerate(ai):
        for j, h in enumerate(human):
            v = iou(a, h)
            if v >= thr:
                pairs.append((v, i, j))
    pairs.sort(reverse=True)
    used_ai, used_h, out = set(), set(), []
    for v, i, j in pairs:
        if i in used_ai or j in used_h:
            continue
        used_ai.add(i)
        used_h.add(j)
        out.append((i, j, v))
    return out


def acceptance_at_k(ai: list, human: list, k: int = 10, thr: float = 0.3) -> float:
    top = ai[:k]
    if not top:
        return 0.0
    matched_ai = {i for (i, _, _) in match(top, human, thr)}
    return len(matched_ai) / min(k, len(ai))


def recall_at_k(ai: list, human: list, k: int = 10, thr: float = 0.3) -> float:
    if not human:
        return 0.0
    matched_h = {j for (_, j, _) in match(ai[:k], human, thr)}
    return len(matched_h) / len(human)


def boundary_delta(ai: list, human: list, thr: float = 0.3) -> float:
    m = match(ai, human, thr)
    if not m:
        return 0.0
    total = 0.0
    for i, j, _ in m:
        a0, a1 = _se(ai[i])
        h0, h1 = _se(human[j])
        total += (abs(a0 - h0) + abs(a1 - h1)) / 2.0
    return (total / len(m)) / 1000.0  # ms -> 秒


def useful_clips_per_hour(matched_count: int, source_seconds: float) -> float:
    if not source_seconds:
        return 0.0
    return matched_count / (source_seconds / 3600.0)

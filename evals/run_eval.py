import json
import os
from evals import scoring


def _load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _sample_metrics(sample_dir):
    meta = _load(os.path.join(sample_dir, "source_meta.json"))
    human = _load(os.path.join(sample_dir, "human_highlights.json"))
    ai = _load(os.path.join(sample_dir, "ai_highlights.json"))
    matched = len(scoring.match(ai[:10], human))
    dur_s = meta.get("duration_ms", 0) / 1000.0
    return {
        "sample_id": meta.get("sample_id", os.path.basename(sample_dir)),
        "Acceptance@10": scoring.acceptance_at_k(ai, human),
        "Recall@10": scoring.recall_at_k(ai, human),
        "BoundaryDelta": scoring.boundary_delta(ai, human),
        "UsefulClipsPerHour": scoring.useful_clips_per_hour(matched, dur_s),
    }


def run(dataset_dir) -> dict:
    samples = []
    for name in sorted(os.listdir(dataset_dir)):
        sd = os.path.join(dataset_dir, name)
        if os.path.isdir(sd) and os.path.exists(os.path.join(sd, "source_meta.json")):
            samples.append(_sample_metrics(sd))
    if not samples:
        return {"samples": [], "aggregate": {"sample_count": 0}}
    keys = ["Acceptance@10", "Recall@10", "BoundaryDelta", "UsefulClipsPerHour"]
    agg = {k: sum(s[k] for s in samples) / len(samples) for k in keys}
    agg["sample_count"] = len(samples)
    return {"samples": samples, "aggregate": agg}

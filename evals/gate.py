import json
import sys
from evals import run_eval

THRESHOLDS = {
    "Acceptance@10": (">=", 0.30),
    "UsefulClipsPerHour": (">=", 3.0),
    "Recall@10": (">=", 0.40),
    "BoundaryDelta": ("<=", 8.0),
}


def evaluate(aggregate: dict) -> dict:
    failures = []
    for metric, (op, thr) in THRESHOLDS.items():
        v = aggregate.get(metric)
        if v is None:
            failures.append(f"{metric} 缺失")
            continue
        ok = (v >= thr) if op == ">=" else (v <= thr)
        if not ok:
            failures.append(f"{metric}={v:.3f} 未达 {op}{thr}")
    return {"passed": not failures, "failures": failures}


def main(dataset_dir):
    report = run_eval.run(dataset_dir)
    res = evaluate(report["aggregate"])
    print(json.dumps({"aggregate": report["aggregate"], **res}, ensure_ascii=False, indent=2))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "evals/dataset/samples"
    sys.exit(main(d))

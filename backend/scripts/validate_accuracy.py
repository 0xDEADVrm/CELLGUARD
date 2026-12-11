"""Reproduce every accuracy number CELLGUARD reports.

    cd backend && python -m scripts.validate_accuracy [--fast] [--skip-detection] [--out ../docs/ACCURACY_RESULTS.json]

Runs (1) the scientific validation suite against analytical / published reference values
and (2) the held-out anomaly-detection evaluation on the seeded synthetic benchmark.
Exit code is non-zero if any validation check fails.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.services.validation import run_all


def _strip(o):
    if isinstance(o, dict):
        return {k: _strip(v) for k, v in o.items() if not k.startswith("_")}
    if isinstance(o, list):
        return [_strip(v) for v in o]
    return o


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true")
    ap.add_argument("--skip-detection", action="store_true")
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    v = run_all(fast=a.fast)
    print(f"Validation: {v['summary']['passed']}/{v['summary']['checks']} checks passed in {v['elapsed_s']:.1f}s")
    for s in v["sections"].values():
        for c in s.get("checks", []):
            print(f"  [{'PASS' if c['passed'] else 'FAIL'}] {c['check']}: result={c['result']} ref={c['reference']} tol={c['tolerance']}")
    out = {"validation": v}
    if not a.skip_detection:
        from app.detection.evaluation import run_evaluation
        ev = _strip(run_evaluation(seed=a.seed))
        out["detection"] = ev
        print(f"\nDetection (seed {a.seed}, held-out synthetic test) — selected: {ev['selected_detector']}")
        for name, r in ev["results"].items():
            r = r.get("combined_rules_or_ml", r)
            m, ci, evt = r["window"], r["ci95"], r["event"]
            label = name if name == "rules_only" else f"rules OR {name}"
            print(f"  {label:22s} P={m['precision']:.3f} R={m['recall']:.3f} F1={m['f1']:.3f} "
                  f"[{ci['f1'][0]:.3f},{ci['f1'][1]:.3f}] FPR={m['fpr']:.4f} FNR={m['fnr']:.3f} "
                  f"TP/FP/TN/FN={m['tp']}/{m['fp']}/{m['tn']}/{m['fn']} "
                  f"event={evt['event_detection_rate']:.2f} lat_p90={evt['latency_s_p90']:.1f}s")
    if a.out:
        Path(a.out).write_text(json.dumps(out, indent=2, default=str))
        print("written", a.out)
    return 0 if not v["summary"]["failed"] else 1


if __name__ == "__main__":
    sys.exit(main())

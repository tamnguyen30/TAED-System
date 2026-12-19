"""Conformal risk control for the trust gate's threshold (replaces the hand-picked 0.5).

Choose the escalation threshold on clean validation data so that the rate of mistakes that are
NOT escalated stays at or below alpha, with the finite-sample guarantee of conformal risk control
(Angelopoulos et al., 2024): pick the largest threshold lam with
    (n / (n + 1)) * R_hat(lam) + 1 / (n + 1) <= alpha,
where R_hat(lam) is the share of calibration emails that are wrong and score below lam. The same
procedure is applied to confidence alone, for comparison. The guarantee holds for data like the
calibration set (clean email); the attacked test set shows how far it carries under attack.

Uses results/revision/scored.csv from revision_experiments.py for the test set.

  python scripts/conformal_gate.py --emails data/demo_emails.parquet --scored results/revision/scored.csv --out results/revision
"""
import argparse
import json
import os
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "scripts")]
from revision_experiments import features  # noqa: E402


def crc_threshold(score, wrong, alpha):
    """Largest lam such that escalating score >= lam keeps uncaught-error risk <= alpha."""
    n = len(score)
    cands = np.unique(np.concatenate([score, [np.inf]]))[::-1]  # high to low: fewer escalations first
    best = None
    for lam in cands:  # escalate if score >= lam; uncaught = wrong and score < lam
        r = np.mean(wrong & (score < lam))
        if n / (n + 1) * r + 1 / (n + 1) <= alpha:
            best = lam
            break
    return best if best is not None else -np.inf


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--emails", required=True)
    ap.add_argument("--scored", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from hybrid_defense import TAEDSystem
    s = TAEDSystem()
    k = pd.read_parquet(a.emails)
    val = k[k.split == "val"]
    # calibration set: the same 3,000 clean validation emails as revision_experiments.py
    val = pd.concat([val[val.label == l].sample(1500, random_state=7) for l in (0, 1)])
    V = features(s, ((val.subject.fillna("") + "\n" + val.body).str[:4000]).tolist())
    wrong_v = (V.pred.values != val.label.values)
    # fit the trust weights on half, calibrate the threshold on the other half (no reuse)
    idx = np.random.default_rng(11).permutation(len(V))
    fit, cal = idx[: len(V) // 2], idx[len(V) // 2:]
    lr = LogisticRegression(class_weight="balanced").fit(V.iloc[fit][["C", "F", "I"]], wrong_v[fit])

    T = pd.read_csv(a.scored)
    T["risk2"] = lr.predict_proba(T[["C", "F", "I"]])[:, 1]
    scores = {"trust_score": (lr.predict_proba(V.iloc[cal][["C", "F", "I"]])[:, 1], T.risk2.values),
              "confidence_only": (1 - V.iloc[cal].C.values, 1 - T.C.values)}
    out = {}
    for alpha in (0.005, 0.01, 0.02):
        for name, (sc_cal, sc_test) in scores.items():
            lam = crc_threshold(sc_cal, wrong_v[cal], alpha)
            esc = sc_test >= lam
            w = T.wrong.values.astype(bool)
            row = {}
            for part, m in (("clean", (T.attack == "clean").values), ("attacked", (T.attack != "clean").values)):
                row[part] = dict(escalation_rate=round(float(esc[m].mean()), 4),
                                 uncaught_error=round(float((w & ~esc)[m].mean()), 4),
                                 meets_alpha=bool((w & ~esc)[m].mean() <= alpha))
            out[f"alpha={alpha}"] = out.get(f"alpha={alpha}", {})
            out[f"alpha={alpha}"][name] = dict(threshold=None if not np.isfinite(lam) else round(float(lam), 5), **row)
    json.dump(out, open(os.path.join(a.out, "conformal_gate.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()

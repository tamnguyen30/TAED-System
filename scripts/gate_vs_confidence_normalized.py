"""What does the Trust Gate add on top of normalization? (Dr. Robin, 2026-12-31; reviewers A1, B, C1, C2)

Final architecture: normalize -> classify -> gate -> (escalated emails go to review).
Both gates see the SAME normalized email and the SAME classifier output; only the escalation rule
differs:
  confidence  escalate the emails with the lowest classifier confidence C
  trust       escalate the emails with the highest learned trust risk from (C, F, I)
  F+I only    the trust score without confidence (what the explanation signals add on their own)

Budgets are set the way a deployment would set them: each gate's threshold is chosen so that it
escalates b% of CLEAN validation emails (no attack data is used to set anything). We then report,
on clean and attacked test emails, how many escalations happen and how many classifier mistakes are
caught (escalated) or left uncaught. A paired bootstrap over emails gives a 95% interval for the
difference trust - confidence in mistakes caught.

Test set, attacks and normalization are those of revision_experiments.py (same seeds), so numbers
line up with results/revision.

  python scripts/gate_vs_confidence_normalized.py --emails data/demo_emails.parquet \
      --pnc data/phishnchips/core_emails.csv --out results/revision
"""
import argparse
import json
import os
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "scripts")]
from rebuild_benchmark import build, load  # noqa: E402
from revision_experiments import features, normalize  # noqa: E402

ATTACKS = ["homoglyph", "leetspeak", "zero_width", "fake_domain", "url_shorten", "prompt_injection", "noise_insertion"]
BUDGETS = [0.01, 0.02, 0.05, 0.10, 0.20]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--emails", required=True)
    ap.add_argument("--pnc", required=True)
    ap.add_argument("--n", type=int, default=500)
    ap.add_argument("--boot", type=int, default=1000)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from hybrid_defense import TAEDSystem
    s = TAEDSystem()

    # ---- calibration on clean validation emails, normalized like everything else
    k = pd.read_parquet(a.emails)
    val = k[k.split == "val"]
    val = pd.concat([val[val.label == l].sample(1500, random_state=7) for l in (0, 1)])
    vt = [normalize(t) for t in ((val.subject.fillna("") + "\n" + val.body).str[:4000])]
    V = features(s, vt)
    V["wrong"] = (V.pred != val.label.values).astype(int)
    lr = LogisticRegression(class_weight="balanced").fit(V[["C", "F", "I"]], V.wrong)
    lr_fi = LogisticRegression(class_weight="balanced").fit(V[["F", "I"]], V.wrong)
    gates = {  # higher = escalate first
        "confidence": lambda D: -D.C.values,
        "trust": lambda D: lr.predict_proba(D[["C", "F", "I"]])[:, 1],
        "F+I only": lambda D: lr_fi.predict_proba(D[["F", "I"]])[:, 1],
    }
    thr = {g: {b: float(np.quantile(f(V), 1 - b)) for b in BUDGETS} for g, f in gates.items()}

    # ---- test: same construction as revision_experiments.py
    parts = []
    for src, path in (("kaggle", a.emails), ("phishnchips", a.pnc)):
        E = load(src, path, a.n)
        B = build(E, ATTACKS)
        parts.append(E.assign(source=src, attack="clean", strength="n/a"))
        parts.append(B.rename(columns={"email": "eid"}).assign(source=src)[["text", "label", "attack", "strength", "source"]])
    T = pd.concat(parts, ignore_index=True)
    X = features(s, [normalize(t) for t in T.text])
    T = pd.concat([T.drop(columns=["text"]).reset_index(drop=True), X], axis=1)
    T["wrong"] = (T.pred != T.label).astype(int)
    S = {g: f(T) for g, f in gates.items()}
    T.to_csv(os.path.join(a.out, "scored_normalized.csv.gz"), index=False)

    att = (T.attack != "clean").values
    cl = ~att
    w = T.wrong.values.astype(bool)
    rng = np.random.default_rng(20261231)
    out = dict(n_val=len(V), n_test=len(T), n_attacked=int(att.sum()), n_clean=int(cl.sum()),
               error_rate=dict(clean=round(w[cl].mean(), 4), attacked=round(w[att].mean(), 4)),
               mistakes=dict(clean=int(w[cl].sum()), attacked=int(w[att].sum())),
               auroc_mistakes={g: dict(clean=round(roc_auc_score(w[cl], S[g][cl]), 4),
                                       attacked=round(roc_auc_score(w[att], S[g][att]), 4)) for g in gates},
               budgets={}, per_attack_at_5pct={})
    for b in BUDGETS:
        row = {}
        esc = {g: S[g] >= thr[g][b] for g in gates}
        for g in gates:
            e = esc[g]
            row[g] = dict(
                escalated_clean=round(e[cl].mean(), 4), escalated_attacked=round(e[att].mean(), 4),
                caught_attacked=int((e & w)[att].sum()), uncaught_attacked_rate=round((~e & w)[att].mean(), 4),
                caught_clean=int((e & w)[cl].sum()), uncaught_clean_rate=round((~e & w)[cl].mean(), 4),
                correct_but_escalated_clean=round((e & ~w)[cl].mean(), 4))
        # paired bootstrap, attacked emails: trust - confidence in mistakes caught
        idx = np.flatnonzero(att)
        d = ((esc["trust"] & w).astype(int) - (esc["confidence"] & w).astype(int))[idx]
        bs = [d[rng.integers(0, len(d), len(d))].sum() for _ in range(a.boot)]
        row["trust_minus_confidence_caught_attacked"] = dict(diff=int(d.sum()), ci95=[int(np.percentile(bs, 2.5)), int(np.percentile(bs, 97.5))])
        out["budgets"][f"{int(b*100)}%"] = row
    e5 = {g: S[g] >= thr[g][0.05] for g in gates}
    for atk in ATTACKS:
        m = (T.attack == atk).values
        out["per_attack_at_5pct"][atk] = dict(
            error=round(w[m].mean(), 4), mistakes=int(w[m].sum()),
            **{f"caught_{g}": int((e5[g] & w)[m].sum()) for g in gates})
    json.dump(out, open(os.path.join(a.out, "gate_vs_confidence_normalized.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()

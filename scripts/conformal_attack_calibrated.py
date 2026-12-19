"""Does conformal risk control for the trust gate survive attacks if it is calibrated on attacks?

Calibrated on clean validation email, the gate's guarantee held on clean test email but not under
attack (conformal_gate.py). Here the calibration set also holds attacked validation emails, and
each attack type is left out of calibration when it is tested (leave-one-attack-out), so the
guarantee is checked on an attack the calibration never saw.

  python scripts/conformal_attack_calibrated.py --emails data/demo_emails.parquet --scored results/revision/scored.csv --out results/revision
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
from rebuild_benchmark import build  # noqa: E402
from conformal_gate import crc_threshold  # noqa: E402

ATTACKS = ["homoglyph", "leetspeak", "zero_width", "fake_domain", "url_shorten", "prompt_injection", "noise_insertion"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--emails", required=True)
    ap.add_argument("--scored", required=True)
    ap.add_argument("--n", type=int, default=400, help="validation emails per label")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from hybrid_defense import TAEDSystem
    s = TAEDSystem()
    k = pd.read_parquet(a.emails)
    val = k[k.split == "val"]
    val = pd.concat([val[val.label == l].sample(a.n, random_state=21) for l in (0, 1)]).reset_index(drop=True)
    E = pd.DataFrame(dict(text=((val.subject.fillna("") + "\n" + val.body).str[:4000]), label=val.label))
    B = build(E, ATTACKS).rename(columns={"email": "eid"})
    C = pd.concat([E.assign(attack="clean"), B[["text", "label", "attack"]]], ignore_index=True)
    F = features(s, C.text)
    C = pd.concat([C.drop(columns=["text"]), F], axis=1)
    C["wrong"] = (C.pred != C.label).values
    # trust weights fit on a separate half of the calibration emails' clean+attacked versions
    rng = np.random.default_rng(5)
    fit_ids = set(rng.choice(len(E), len(E) // 2, replace=False))
    eid = np.r_[np.arange(len(E)), B.eid.values]
    is_fit = np.array([e in fit_ids for e in eid])
    lr = LogisticRegression(class_weight="balanced").fit(C.loc[is_fit, ["C", "F", "I"]], C.wrong[is_fit])
    cal = C[~is_fit].copy()
    cal["risk"] = lr.predict_proba(cal[["C", "F", "I"]])[:, 1]

    T = pd.read_csv(a.scored)
    T["risk3"] = lr.predict_proba(T[["C", "F", "I"]])[:, 1]
    w = T.wrong.values.astype(bool)
    out = {}
    for alpha in (0.005, 0.01):
        res = {}
        for held in ATTACKS:
            m_cal = (cal.attack != held).values
            m_test = (T.attack == held).values
            for name, sc_cal, sc_test in (("trust_score", cal.risk.values, T.risk3.values),
                                          ("confidence_only", 1 - cal.C.values, 1 - T.C.values)):
                lam = crc_threshold(sc_cal[m_cal], cal.wrong.values[m_cal], alpha)
                esc = sc_test >= lam
                res.setdefault(held, {})[name] = dict(
                    escalation_rate=round(float(esc[m_test].mean()), 4),
                    uncaught_error=round(float((w & ~esc)[m_test].mean()), 4),
                    meets_alpha=bool((w & ~esc)[m_test].mean() <= alpha),
                    clean_escalation=round(float(esc[(T.attack == "clean").values].mean()), 4))
        out[f"alpha={alpha}"] = res
    json.dump(out, open(os.path.join(a.out, "conformal_attack_calibrated.json"), "w"), indent=1)
    for al, res in out.items():
        print(al)
        for h, r in res.items():
            print(f"  held-out {h:17s}", {n: (v["uncaught_error"], v["escalation_rate"], v["meets_alpha"]) for n, v in r.items()})


if __name__ == "__main__":
    main()

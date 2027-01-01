"""Trust score v2: one pre-registered attempt to make the gate beat confidence after normalization.

WHY. After normalization the Trust Gate ranks classifier mistakes worse than confidence
(results/revision/GATE_ABLATION.md). Normalization removes the obfuscation that F and I used to
notice, so the gate no longer sees that someone tampered with the email.

DESIGN (fixed before any test run; committed first, then run once):
  features on the NORMALIZED email: C (confidence), F (explanation alignment), I (instability)
  plus two tamper signals from the RAW email:
    obf  obfuscation ratio of the raw email (TAEDSystem._obfuscation_ratio)
    dp   |p(raw) - p(normalized)|: how much normalization moved the classifier
  combiner: logistic regression (class_weight=balanced) on standardized features, target = the
  classifier is wrong on the normalized email.
  fit data: VALIDATION split only: 1,500 clean emails per label (as before) + 300 per label with the
  7 attacks at strengths 0.1/0.3/0.5.
  PRIMARY: leave-one-attack-out. For each attack type, the combiner is fit without that attack's
  validation emails and scored on that attack's test emails (the gate never saw the attack type).
  Budgets: thresholds escalate b% of CLEAN validation email, b in 1, 2, 5, 10, 20.

TEST (used once): 1,000 emails per label from the Kaggle test split that are NOT in the earlier
test sample (rebuild_benchmark.load(..., 500)), with the same 7 attacks and strengths.

PRIMARY OUTCOME: classifier mistakes caught on attacked test email at the 5% budget, trust v2 (LOAO)
minus confidence, with a paired bootstrap 95% CI. Also reported: every budget; per attack;
escalation of CORRECT attacked and clean emails (the cost); AUROC for mistakes.

PREDICTIONS (written before the test):
  - v2 catches more mistakes than confidence overall at 5% (CI above 0), driven by homoglyph,
    leetspeak, zero_width and noise_insertion, where obf and dp are informative.
  - no gain on fake_domain, url_shorten, prompt_injection (no character tampering to see).
  - v2 escalates many more CORRECT attacked emails than confidence (it flags tampering, not just
    doubt). That is a cost and will be reported as one.
  - Against PWWS (synonym swaps, no character tampering) v2 would not beat the confidence gate;
    not tested here.

  python scripts/trust_v2_prereg.py --emails data/demo_emails.parquet --out results/revision
"""
import argparse
import hashlib
import json
import os
import sys

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "scripts")]
from rebuild_benchmark import build, load  # noqa: E402
from revision_experiments import ZW, features, normalize  # noqa: E402

ATTACKS = ["homoglyph", "leetspeak", "zero_width", "fake_domain", "url_shorten", "prompt_injection", "noise_insertion"]
BUDGETS = [0.01, 0.02, 0.05, 0.10, 0.20]
FEATS = ["C", "F", "I", "obf", "dp"]


def score(s, texts):
    """Features of the normalized email plus the two raw-email tamper signals."""
    X = features(s, [normalize(t) for t in texts]).reset_index(drop=True)
    p_raw = np.array([s._classify_phishing_risk(ZW.sub("", t))["confidence"] for t in texts])
    X["obf"] = [s._obfuscation_ratio(t) for t in texts]
    X["dp"] = np.abs(p_raw - X.p.values)
    return X


def emails(split, per_label, seed, exclude=None):
    k = pd.read_parquet(EMAILS)
    d = k[k.split == split].copy()
    d["text"] = (d.subject.fillna("") + "\n" + d.body).str[:4000]
    if exclude is not None:
        d = d[~d.text.isin(exclude)]
    return pd.concat([d[d.label == l].sample(per_label, random_state=seed) for l in (0, 1)])[["text", "label"]].reset_index(drop=True)


def with_attacks(E):
    B = build(E, ATTACKS).rename(columns={"email": "eid"})[["text", "label", "attack", "strength"]]
    return pd.concat([E.assign(attack="clean", strength="n/a"), B], ignore_index=True)


def main():
    global EMAILS
    ap = argparse.ArgumentParser()
    ap.add_argument("--emails", required=True)
    ap.add_argument("--boot", type=int, default=1000)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    EMAILS = a.emails
    from hybrid_defense import TAEDSystem
    s = TAEDSystem()
    design = open(__file__, "rb").read()
    design_sha = hashlib.sha256(design[:design.index(b"def main")]).hexdigest()[:16]

    # ---- fit on validation only
    vclean = emails("val", 1500, 7)
    vatt = with_attacks(emails("val", 300, 11))
    vatt = vatt[vatt.attack != "clean"]
    V = pd.concat([vclean.assign(attack="clean", strength="n/a"), vatt], ignore_index=True)
    V = pd.concat([V.reset_index(drop=True), score(s, V.text.tolist())], axis=1)
    V["wrong"] = (V.pred != V.label).astype(int)
    vc = (V.attack == "clean").values

    def fit(mask):
        return make_pipeline(StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=1000)).fit(V.loc[mask, FEATS], V.wrong[mask])

    m_all = fit(np.ones(len(V), bool))
    m_loao = {atk: fit((V.attack != atk).values) for atk in ATTACKS}

    def thresholds(scores_clean_val):
        return {b: float(np.quantile(scores_clean_val, 1 - b)) for b in BUDGETS}

    thr_conf = thresholds(-V.C.values[vc])
    thr_all = thresholds(m_all.predict_proba(V.loc[vc, FEATS])[:, 1])
    thr_loao = {atk: thresholds(m.predict_proba(V.loc[vc, FEATS])[:, 1]) for atk, m in m_loao.items()}

    # ---- the one test run: fresh Kaggle test emails
    old = set(load("kaggle", a.emails, 500).text)
    T = with_attacks(emails("test", 1000, 20261231, exclude=old))
    T = pd.concat([T.reset_index(drop=True), score(s, T.text.tolist())], axis=1)
    T["wrong"] = (T.pred != T.label).astype(int)
    T.drop(columns=["text"]).to_csv(os.path.join(a.out, "trust_v2_scored.csv.gz"), index=False)
    att = (T.attack != "clean").values
    w = T.wrong.values.astype(bool)

    s_conf = -T.C.values
    s_all = m_all.predict_proba(T[FEATS])[:, 1]
    # LOAO: each attacked email is scored by the model that never saw its attack type; clean emails by m_all
    s_loao = s_all.copy()
    for atk, m in m_loao.items():
        mk = (T.attack == atk).values
        s_loao[mk] = m.predict_proba(T.loc[mk, FEATS])[:, 1]

    def esc_loao(b):
        e = s_all >= thr_all[b]
        for atk in ATTACKS:
            mk = (T.attack == atk).values
            e[mk] = s_loao[mk] >= thr_loao[atk][b]
        return e

    gates = {"confidence": lambda b: s_conf >= thr_conf[b], "trust_v2_loao": esc_loao,
             "trust_v2_all": lambda b: s_all >= thr_all[b]}
    rng = np.random.default_rng(20270101)
    out = dict(design_sha=design_sha, n_val=len(V), n_test=len(T), n_test_attacked=int(att.sum()),
               mistakes=dict(clean=int(w[~att].sum()), attacked=int(w[att].sum())),
               weights_all=dict(zip(FEATS, np.round(m_all[-1].coef_[0], 3).tolist())),
               auroc_mistakes_attacked=dict(confidence=round(roc_auc_score(w[att], s_conf[att]), 4),
                                            trust_v2_loao=round(roc_auc_score(w[att], s_loao[att]), 4)),
               budgets={}, per_attack_5pct={})
    for b in BUDGETS:
        row = {}
        E = {g: f(b) for g, f in gates.items()}
        for g, e in E.items():
            row[g] = dict(caught_attacked=int((e & w)[att].sum()), caught_clean=int((e & w)[~att].sum()),
                          escalated_clean=round(e[~att].mean(), 4), escalated_attacked=round(e[att].mean(), 4),
                          correct_attacked_escalated=round((e & ~w)[att].mean(), 4))
        d = ((E["trust_v2_loao"] & w).astype(int) - (E["confidence"] & w).astype(int))[att]
        bs = [d[rng.integers(0, len(d), len(d))].sum() for _ in range(a.boot)]
        row["loao_minus_confidence"] = dict(diff=int(d.sum()), ci95=[int(np.percentile(bs, 2.5)), int(np.percentile(bs, 97.5))])
        out["budgets"][f"{int(b*100)}%"] = row
    E5 = {g: f(0.05) for g, f in gates.items()}
    for atk in ATTACKS:
        mk = (T.attack == atk).values
        out["per_attack_5pct"][atk] = dict(mistakes=int(w[mk].sum()), **{g: int((E5[g] & w)[mk].sum()) for g in gates})
    json.dump(out, open(os.path.join(a.out, "trust_v2_result.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()

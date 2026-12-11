"""Experiments answering the ACNS 2027 reviews (paper #150), on the current TAED pipeline.

R-C1  Gate ablation: at the SAME review budget, which gate sends more of the model's mistakes
      for review? Never / always / confidence-only (tuned) / split-conformal (LAC) / learned
      trust score, with the downstream step held fixed.
R-A1, R-C2  Simple normalization vs the gate, and both together; latency on one basis (ms/email).
R-A2, R-B  Is the trust score a better mistake detector than confidence? AUROC for mistakes and
      the area under the risk-coverage curve (AURC), both standard selective-prediction metrics.

The learned weights are refit here on the CLEAN validation split only (the deployed weights also
saw simple leet/homoglyph examples), so no gate sees TAED's attack code before testing.
Downstream after escalation is reported two ways: (a) review resolves the email (oracle), and
(b) a fixed automatic second step: the same model on normalized text, plus the rule override.

  python scripts/revision_experiments.py --emails data/demo_emails.parquet --pnc data/phishnchips/core_emails.csv --out results/revision
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "scripts")]
from rebuild_benchmark import build, load  # noqa: E402

ZW = re.compile("[​‌‍⁠﻿­]")
# Generic leet/look-alike folding inside words (letters around a digit or symbol), plus a few
# Cyrillic/Greek confusables. This is a strong, attack-aware baseline, like the paper's Table 7.
FOLD = {"0": "o", "1": "l", "3": "e", "4": "a", "@": "a", "$": "s", "5": "s", "7": "t", "!": "i",
        "9": "g", "8": "b", "2": "z", "6": "g", "а": "a", "е": "e", "о": "o", "р": "p", "с": "c",
        "х": "x", "у": "y", "і": "i", "ο": "o", "α": "a", "ε": "e"}
WORD = re.compile(r"\S+")


def normalize(t):
    t = unicodedata.normalize("NFKC", ZW.sub("", t))

    def fold(m):
        w = m.group(0)
        if not re.search(r"[A-Za-z]", w) or w.startswith(("http", "www")) or "@" in w[1:-1] and "." in w:
            return w  # numbers, links and addresses stay as they are
        return "".join(FOLD.get(c, c) for c in w)
    return WORD.sub(fold, t)


def features(s, texts):
    rows = []
    for t in texts:
        t0 = time.perf_counter()
        t = ZW.sub("", t)
        p = s._classify_phishing_risk(t)["confidence"]
        t1 = time.perf_counter()
        pred = int(p >= .5)
        F, I, _, _ = s._trust_components(t, pred)
        t2 = time.perf_counter()
        rows.append(dict(p=p, pred=pred, C=max(p, 1 - p), F=F, I=I, obf=s._obfuscation_ratio(t),
                         ms_model=(t1 - t0) * 1e3, ms_trust=(t2 - t1) * 1e3))
    return pd.DataFrame(rows)


def aurc(score_conf, wrong):
    """Area under the risk-coverage curve: accept the most confident first; lower is better."""
    order = np.argsort(-score_conf)
    w = np.asarray(wrong)[order]
    risks = np.cumsum(w) / np.arange(1, len(w) + 1)
    return float(risks.mean())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--emails", required=True)
    ap.add_argument("--pnc", required=True)
    ap.add_argument("--n", type=int, default=500, help="emails per label per source")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from hybrid_defense import TAEDSystem
    s = TAEDSystem()

    # ---- calibration: clean validation split only
    k = pd.read_parquet(a.emails)
    val = k[k.split == "val"]
    val = pd.concat([val[val.label == l].sample(1500, random_state=7) for l in (0, 1)])
    vt = ((val.subject.fillna("") + "\n" + val.body).str[:4000]).tolist()
    V = features(s, vt)
    V["wrong"] = (V.pred != val.label.values).astype(int)
    lr = LogisticRegression(class_weight="balanced").fit(V[["C", "F", "I"]], V.wrong)
    risk = lambda D: lr.predict_proba(D[["C", "F", "I"]])[:, 1]
    # split-conformal, LAC score = 1 - p(true label); a prediction set with != 1 label -> escalate
    p_true = np.where(val.label.values == 1, V.p, 1 - V.p)
    cal_scores = 1 - p_true

    # ---- test: clean + TAED attacks (no paraphrase), in- and out-of-distribution
    parts = []
    for src, path in (("kaggle", a.emails), ("phishnchips", a.pnc)):
        E = load(src, path, a.n)
        B = build(E, ["homoglyph", "leetspeak", "zero_width", "fake_domain", "url_shorten",
                      "prompt_injection", "noise_insertion"])
        parts.append(E.assign(source=src, attack="clean", strength="n/a"))
        parts.append(B.rename(columns={"email": "eid"}).assign(source=src)[["text", "label", "attack", "strength", "source"]])
    T = pd.concat(parts, ignore_index=True)
    print(f"test texts: {len(T)}", flush=True)
    X = features(s, T.text)
    Xn = features(s, [normalize(t) for t in T.text])
    T = pd.concat([T.reset_index(drop=True), X], axis=1)
    T["wrong"] = (T.pred != T.label).astype(int)
    T["wrong_norm"] = (Xn.pred.values != T.label.values).astype(int)
    T["risk"] = risk(T)
    T["ms_norm"] = Xn.ms_model.values
    T.drop(columns=["text"]).to_csv(os.path.join(a.out, "scored.csv"), index=False)

    att = T[T.attack != "clean"]
    out = dict(n_test=len(T), n_attacked=len(att),
               mistake_detection={}, budget_curves={}, normalization={}, latency_ms={})
    # mistake detection on attacked texts (higher score = more likely a mistake)
    for name, sc in (("confidence", -att.C), ("trust_score_learned", att.risk), ("trust_C_only_refit", -att.C)):
        out["mistake_detection"][name] = dict(auroc=round(roc_auc_score(att.wrong, sc), 4))
    out["mistake_detection"]["confidence"]["aurc"] = round(aurc(att.C.values, att.wrong.values), 5)
    out["mistake_detection"]["trust_score_learned"]["aurc"] = round(aurc(-att.risk.values, att.wrong.values), 5)
    out["mistake_detection"].pop("trust_C_only_refit")

    # same review budget: escalate the top b% by each score, report mistakes still let through
    for b in (0.02, 0.05, 0.10, 0.20):
        row = {}
        n_esc = int(round(b * len(att)))
        for name, sc in (("confidence_only", -att.C.values), ("trust_score", att.risk.values),
                         ("random", np.random.default_rng(0).random(len(att)))):
            esc = np.zeros(len(att), bool)
            esc[np.argsort(-sc)[:n_esc]] = True
            w = att.wrong.values.astype(bool)
            # (a) oracle review fixes escalated; (b) fixed automatic step: model on normalized text
            fixed_b = np.where(esc, att.wrong_norm.values.astype(bool), w)
            row[name] = dict(mistakes_caught=int((esc & w).sum()), mistakes_total=int(w.sum()),
                             residual_error_oracle=round(float((w & ~esc).mean()), 4),
                             residual_error_auto=round(float(fixed_b.mean()), 4))
        out["budget_curves"][f"{int(b * 100)}%"] = row

    # conformal at fixed alpha (coverage guarantee on clean data), escalation rate it implies
    out["conformal"] = {}
    for alpha in (0.01, 0.02, 0.05):
        n = len(cal_scores)
        q = np.quantile(cal_scores, min(1, np.ceil((n + 1) * (1 - alpha)) / n), method="higher")
        sets = [(int(1 - p <= q) + int(p <= q)) for p in att.p]  # labels whose score passes
        esc = np.array([k != 1 for k in sets])
        w = att.wrong.values.astype(bool)
        out["conformal"][f"alpha={alpha}"] = dict(escalation_rate=round(float(esc.mean()), 4),
                                                   mistakes_caught=int((esc & w).sum()), mistakes_total=int(w.sum()))

    # normalization vs gate vs both (attacked texts, per attack type)
    thr = float(np.quantile(risk(V), .95))  # 5% clean review budget, set on validation
    esc_gate = att.risk.values >= thr
    for name, G in list(att.groupby("attack")) + [("all attacks", att)]:
        g = G.index
        e = esc_gate[att.index.get_indexer(g)]
        out["normalization"][name] = dict(
            n=len(G),
            error_model=round(G.wrong.mean(), 4),
            error_normalized=round(G.wrong_norm.mean(), 4),
            uncaught_gate=round(float((G.wrong.values.astype(bool) & ~e).mean()), 4),
            uncaught_norm_plus_gate=round(float((G.wrong_norm.values.astype(bool) & ~e).mean()), 4),
            escalation_rate=round(float(e.mean()), 4))
    cl = T[T.attack == "clean"]
    out["clean"] = dict(error_model=round(cl.wrong.mean(), 4), error_normalized=round(cl.wrong_norm.mean(), 4),
                        escalation_rate_gate=round(float((cl.risk.values >= thr).mean()), 4))
    out["latency_ms"] = dict(model=round(T.ms_model.median(), 2), normalize_plus_model=round(T.ms_norm.median(), 2),
                             trust_components=round(T.ms_trust.median(), 2))
    out["trust_weights_refit_clean"] = dict(coef=lr.coef_[0].round(3).tolist(), intercept=round(float(lr.intercept_[0]), 3),
                                            threshold_5pct=round(thr, 4))
    json.dump(out, open(os.path.join(a.out, "summary.json"), "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()

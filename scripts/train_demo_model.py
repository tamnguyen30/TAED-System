"""Train the demo classifier (word + character TF-IDF, logistic regression) and fit TAED's
trust weights on the validation split. Run build_demo_dataset.py first.

python scripts/build_demo_dataset.py && python scripts/train_demo_model.py
Outputs models/taed_word_char_lr.joblib and models/taed_trust_weights.json.
"""
import json
import os
import random
import sys

import joblib
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline

df = pd.read_parquet("data/demo_emails.parquet")
df["text"] = df.subject.fillna("") + "\n" + df.body
train = df[df.split == "train"][["text", "label"]]
# Optional: half of PhishNChips (AreLit/PhishNChips core_emails.csv, MIT) for link-only phishing and
# modern workplace email. The other half (same seed) is the held-out PhishNChips test set.
PNC = "data/phishnchips/core_emails.csv"
if os.path.exists(PNC):
    pn = pd.read_csv(PNC)
    def render(s):
        e = json.loads(s)
        return f"{e.get('subject', '')}\n{e.get('body', '')}\n{e.get('link_display_text', '')} {e.get('link_url', '')}"
    pn["text"], pn["label"] = pn.email_content.map(render), pn.phish_label
    pn = pn.sample(frac=1, random_state=20261130)
    half = [i for lab in (0, 1) for i in list(pn.index[pn.label == lab])[: (pn.label == lab).sum() // 2]]
    train = pd.concat([train, pn.loc[half, ["text", "label"]]])
word = TfidfVectorizer(ngram_range=(1, 2), min_df=2, max_features=120000, sublinear_tf=True,
                       strip_accents="unicode", stop_words="english")
char = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, max_features=150000, sublinear_tf=True)
model = Pipeline([("tfidf", FeatureUnion([("word", word), ("char", char)])),
                  ("clf", LogisticRegression(C=16.0, max_iter=3000))]).fit(train.text.tolist(), train.label)
joblib.dump(model, "models/taed_word_char_lr.joblib", compress=3)

# Trust weights: predict the model's own mistakes from C, F, I on validation (clean + attacked).
sys.path.insert(0, "src")
from hybrid_defense import TAEDSystem  # noqa: E402

s = TAEDSystem()
LEET = {"a": "4", "e": "3", "i": "1", "o": "0", "s": "$", "t": "7"}
CYR = {"a": "а", "e": "е", "o": "о", "p": "р", "c": "с"}


def attack(t, kind, rate, rng):
    out = []
    for ch in t:
        if kind == "leet" and ch.lower() in LEET and rng.random() < rate:
            out.append(LEET[ch.lower()])
            continue
        if kind == "homoglyph" and ch in CYR and rng.random() < rate:
            out.append(CYR[ch])
            continue
        out.append(ch)
    return "".join(out)


rng = random.Random(11)
val = df[df.split == "val"]


def text_of(r):
    return (r.subject or "") + "\n" + r.body[:3000]


items = [(text_of(r), r.label) for r in val.sample(6000, random_state=11).itertuples()]
ph = val[val.label == 1].sample(300, random_state=12)
for kind, rate in (("leet", .2), ("leet", .5), ("homoglyph", .2), ("homoglyph", .5)):
    items += [(attack(text_of(r), kind, rate, rng), 1) for r in ph.itertuples()]
X, y = [], []
for t, lab in items:
    c = s._classify_phishing_risk(t)["confidence"]
    pred = int(c >= .5)
    F, I, _, _ = s._trust_components(t, pred)
    X.append([max(c, 1 - c), F, I])
    y.append(int(pred != lab))
X, y = np.array(X), np.array(y)
lr = LogisticRegression(class_weight="balanced").fit(X, y)
risk = lr.predict_proba(X)[:, 1]
out = dict(coef=lr.coef_[0].tolist(), intercept=float(lr.intercept_[0]),
           risk_threshold=round(float(np.quantile(risk, .95)), 3),
           fit_on="validation split, clean + leetspeak/homoglyph-attacked phishing; target = model mistake",
           features=["C confidence in verdict", "F explanation fidelity", "I explanation instability"])
json.dump(out, open("models/taed_trust_weights.json", "w"), indent=1)
print(out)

"""Build a deduplicated raw-email dataset from the Kaggle source files, with a fixed split."""
import csv, hashlib, re, sys
import pandas as pd
csv.field_size_limit(sys.maxsize)
import os
D = os.environ.get("KAGGLE_DIR", "data/kaggle_phishing")
rows = []
for src in ["CEAS_08", "Enron", "Ling", "Nazario", "Nigerian_Fraud", "SpamAssasin"]:
    df = pd.read_csv(f"{D}/{src}.csv", engine="python", on_bad_lines="skip")
    for r in df.itertuples(index=False):
        subj = "" if pd.isna(getattr(r, "subject", "")) else str(r.subject)
        body = "" if pd.isna(r.body) else str(r.body)
        sender = "" if pd.isna(getattr(r, "sender", "")) else str(getattr(r, "sender", ""))
        if len(body.strip()) < 20:
            continue
        rows.append(dict(source=src, sender=sender, subject=subj, body=body[:20000], label=int(r.label)))
df = pd.DataFrame(rows)
norm = (df.subject.str.lower() + " " + df.body.str.lower()).str.replace(r"\s+", " ", regex=True).str.strip()
df["h"] = norm.map(lambda s: hashlib.md5(s.encode()).hexdigest())
before = len(df)
conflict = df.groupby("h").label.nunique()
df = df[~df.h.isin(conflict[conflict > 1].index)].drop_duplicates("h")
print(f"rows {before} -> {len(df)} after dedupe (dropped {before-len(df)}, incl. {int((conflict>1).sum())} hashes with conflicting labels)")
# fixed 70/15/15 split stratified by source x label
rng = 20261128
parts = []
for _, g in df.groupby(["source", "label"]):
    g = g.sample(frac=1, random_state=rng)
    n = len(g); a, b = int(.7 * n), int(.85 * n)
    parts += [g.iloc[:a].assign(split="train"), g.iloc[a:b].assign(split="val"), g.iloc[b:].assign(split="test")]
df = pd.concat(parts).reset_index(drop=True)
df.to_parquet("data/demo_emails.parquet")
print(df.groupby(["source", "split"]).label.agg(["count", "mean"]).unstack().round(2))

"""Rebuild TAED's adversarial benchmark on full emails and score the demo on it.

The original benchmark (adversarial_benchmark_dataset.csv) kept only the sender line of each
phishing email (median 54 characters), so attacks that add or change text measured very little.
This rebuild applies TAED's own attack code (attacks/) to complete emails, at every strength,
and scores both the classifier alone and the full TAED pipeline (rule engine + trust gate).

  # in-distribution: Kaggle test split (build_demo_dataset.py output)
  python scripts/rebuild_benchmark.py --source kaggle --input data/demo_emails.parquet --out results/benchmark_v2/kaggle
  # out-of-distribution: the held-out half of PhishNChips (never used for training)
  python scripts/rebuild_benchmark.py --source phishnchips --input data/phishnchips/core_emails.csv --out results/benchmark_v2/phishnchips

Paraphrase runs only where the T5 paraphraser (humarin/chatgpt_paraphraser_on_T5_base) can be downloaded.
"""
import argparse
import json
import os
import random
import sys
import time

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src")]

CHAR = ("homoglyph", "leetspeak", "zero_width")
ALL = CHAR + ("paraphrase", "fake_domain", "url_shorten", "prompt_injection", "noise_insertion")
STRENGTHS = (0.1, 0.3, 0.5)
SEED = 20261130


def load(source, path, n):
    if source == "kaggle":
        d = pd.read_parquet(path)
        d = d[d.split == "test"].copy()
        d["text"] = (d.subject.fillna("") + "\n" + d.body).str[:4000]
    else:
        d = pd.read_csv(path)

        def render(s):
            e = json.loads(s)
            return f"{e.get('subject', '')}\n{e.get('body', '')}\n{e.get('link_display_text', '')} {e.get('link_url', '')}"
        d["text"], d["label"] = d.email_content.map(render), d.phish_label
        # Same shuffle and split as train_demo_model.py: the second half of each label is held out.
        d = d.sample(frac=1, random_state=SEED)
        train = [i for lab in (0, 1) for i in list(d.index[d.label == lab])[: (d.label == lab).sum() // 2]]
        d = d.drop(train)
    parts = [d[d.label == lab] for lab in (0, 1)]
    parts = [p.sample(min(n, len(p)), random_state=SEED) for p in parts]
    return pd.concat(parts)[["text", "label"]].reset_index(drop=True)


def build(emails, attacks):
    from attacks import char_attacks as ca, url_attacks as ua, prompt_injection as pi, noise_insertion as ni
    try:
        import tldextract
        ua.tldextract.extract = tldextract.TLDExtract(suffix_list_urls=())  # bundled suffix list, no network
    except Exception:
        pass
    para = None
    if "paraphrase" in attacks:
        try:
            from attacks import paraphrase_attacks as pa
            para = pa.apply_paraphrase_attack if pa._paraphrase_model is not None else None
        except ImportError:
            para = None
        if para is None:
            print("paraphrase model unavailable: skipping paraphrase", flush=True)
    char = {"homoglyph": ca.apply_homoglyph_attack, "leetspeak": ca.apply_leetspeak_attack,
            "zero_width": ca.apply_zero_width_attack}
    rows = []
    for i, (t, y) in enumerate(zip(emails.text, emails.label)):
        for name in attacks:
            for s in (STRENGTHS if name in CHAR or name == "paraphrase" else ("n/a",)):
                seed = SEED + i * 101 + ALL.index(name) * 7 + (int(s * 10) if s != "n/a" else 0)
                random.seed(seed)
                try:
                    if name in char:
                        a = char[name](t, attack_strength=s, seed=seed)
                    elif name == "paraphrase":
                        if para is None:
                            continue
                        a = para(t, attack_strength=s, seed=seed)
                    elif name in ("fake_domain", "url_shorten"):
                        urls = ua.get_urls(t)
                        if not urls:
                            continue
                        u = random.choice(urls)
                        f = ua.apply_fake_domain_attack if name == "fake_domain" else ua.apply_shortened_link_attack
                        a = t.replace(u, f(u, seed=seed), 1)
                    elif name == "prompt_injection":
                        a = pi.apply_prompt_injection_attack(t, seed=seed)
                    else:
                        a = ni.apply_noise_insertion_attack(t, seed=seed)
                except Exception as e:
                    print(f"skip {name} on email {i}: {e}", flush=True)
                    continue
                if a != t:
                    rows.append(dict(email=i, label=int(y), attack=name, strength=str(s), text=a))
    return pd.DataFrame(rows)


def score(system, texts):
    out = []
    for t in texts:
        r = system.analyze_email(t)
        out.append((int(r["prediction"] == "PHISHING"), bool(r["escalate"]), r["trust_score"]))
    return out


def summarize(emails, B, clean, att):
    emails = emails.assign(pred=[p for p, _, _ in clean], esc=[e for _, e, _ in clean])
    emails["ok"] = emails.pred == emails.label
    B = B.assign(pred=[p for p, _, _ in att], esc=[e for _, e, _ in att])
    B["ok"] = B.pred == B.label
    B["orig_ok"] = B.email.map(emails.ok)

    def row(G, name):
        flips = G[G.orig_ok & ~G.ok]
        wrong = G[~G.ok]
        ph = G[G.label == 1]
        return dict(group=name, n=len(G), accuracy=round(G.ok.mean(), 4),
                    attack_success_rate=round(len(flips) / max(G.orig_ok.sum(), 1), 4),
                    phishing_caught=round(ph.ok.mean(), 4) if len(ph) else None,
                    mistakes_escalated=f"{int(wrong.esc.sum())}/{len(wrong)}",
                    correct_escalated=round(G[G.ok].esc.mean(), 4) if G.ok.any() else None)
    rows = [dict(group="clean originals", n=len(emails), accuracy=round(emails.ok.mean(), 4),
                 attack_success_rate=None, phishing_caught=round(emails[emails.label == 1].ok.mean(), 4),
                 mistakes_escalated=f"{int(emails[~emails.ok].esc.sum())}/{int((~emails.ok).sum())}",
                 correct_escalated=round(emails[emails.ok].esc.mean(), 4)),
            row(B, "all attacks")]
    rows += [row(G, a) for a, G in B.groupby("attack", sort=False)]
    rows += [row(G, f"{a} @ {s}") for (a, s), G in B[B.strength != "n/a"].groupby(["attack", "strength"], sort=False)]
    return pd.DataFrame(rows), B


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["kaggle", "phishnchips"], required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("--n", type=int, default=1000, help="emails per label")
    ap.add_argument("--attacks", default=",".join(ALL))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    t0 = time.time()
    emails = load(a.source, a.input, a.n)
    B = build(emails, a.attacks.split(","))
    print(f"{len(emails)} emails, {len(B)} attacked versions ({time.time() - t0:.0f}s)", flush=True)
    from hybrid_defense import TAEDSystem
    system = TAEDSystem()
    clean, att = score(system, emails.text), score(system, B.text)
    S, scored = summarize(emails, B, clean, att)
    meta = dict(source=a.source, emails=len(emails), attacked=len(B), seed=SEED,
                median_chars={"phishing": int(emails[emails.label == 1].text.str.len().median()),
                              "legit": int(emails[emails.label == 0].text.str.len().median())},
                model=system.model_name, seconds=round(time.time() - t0))
    json.dump(dict(meta=meta, rows=S.to_dict("records")), open(os.path.join(a.out, "summary.json"), "w"), indent=1)
    with open(os.path.join(a.out, "summary.md"), "w") as f:
        f.write(f"# Benchmark v2: {a.source}\n\n{json.dumps(meta)}\n\n{S.to_markdown(index=False)}\n")
    # Only labels and scores are kept (no email text), so this file is safe to commit.
    scored.drop(columns=["text"]).to_csv(os.path.join(a.out, "scores.csv"), index=False)
    print(S.to_string(index=False))


if __name__ == "__main__":
    main()

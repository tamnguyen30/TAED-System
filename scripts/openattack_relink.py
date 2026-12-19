"""Re-check OpenAttack successes after repairing their links.

OpenAttack re-joins tokens with spaces, which breaks every URL ("https :// evil . com /"), so an
adversarial email as written could not phish anyone. A real attacker would keep the link working,
so this script collapses the spaces inside each broken link and asks the same victim again.
Reported: successes that still pass with a working link.

  python scripts/openattack_relink.py --results results/openattack --pnc data/phishnchips/core_emails.csv
"""
import argparse
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "scripts")]
TOK = re.compile(r"\w+|[^\w\s]+")
URL = re.compile(r"https?://\S+")


def relink(adversarial, original):
    """Put each original link back where OpenAttack's re-spaced copy of it sits.

    Attacks swap tokens one for one, so the k-th link of the original occupies the same number of
    tokens in the adversarial text, starting at its k-th 'http' token."""
    toks = adversarial.split()
    for u in URL.findall(original):
        n = len(TOK.findall(u))
        for i, t in enumerate(toks):
            if t.lower().startswith("http") and i + 1 < len(toks) and toks[i + 1].startswith(":"):
                pieces, j = [], i
                while j < len(toks) and len(TOK.findall(" ".join(pieces))) < n:
                    pieces.append(toks[j]); j += 1
                toks[i:j] = [u]
                break
    return " ".join(toks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--pnc", required=True)
    a = ap.parse_args()
    from hybrid_defense import TAEDSystem
    from revision_experiments import normalize
    s = TAEDSystem()
    passed = {
        "model": lambda t: s._classify_phishing_risk(t)["confidence"] < .5,
        "normalized": lambda t: s._classify_phishing_risk(normalize(t))["confidence"] < .5,
        "full": lambda t: (lambda r: r["prediction"] != "PHISHING" and not r["escalate"])(s.analyze_email(normalize(t))),
    }
    from rebuild_benchmark import load
    E = load("phishnchips", a.pnc, 100)
    originals = [" ".join(t.split()[:120]) for t in E[E.label == 1].head(100).text]
    out = {}
    for f in sorted(glob.glob(os.path.join(a.results, "*.json"))):
        if f.endswith("relinked.json"):
            continue
        d = json.load(open(f))
        sm = d["summary"]
        succ = [r for r in d["rows"] if r.get("success")]
        fixed = [relink(r["adversarial"], originals[r["i"]]) for r in succ]
        ok = [t for r, t in zip(succ, fixed) if all(u in t for u in URL.findall(originals[r["i"]]))]
        has_link = len(ok)
        still = sum(passed[sm["victim"]](t) for t in ok)  # only emails whose links were fully restored
        out[f"{sm['attacker']}-{sm['victim']}"] = dict(attacked=sm["attacked"], success_as_written=len(succ),
                                                      success_with_working_link=still, links_repaired=has_link)
        print(f"{sm['attacker']:11s} {sm['victim']:10s} as written {len(succ):3d}/100 -> with working link {still:3d}/100")
    json.dump(out, open(os.path.join(a.results, "relinked.json"), "w"), indent=1)


if __name__ == "__main__":
    main()

"""Query-based adversarial attacks (OpenAttack) against the whole TAED pipeline.

Answers ACNS reviews A4, B and C3: the earlier adaptive test only paraphrased with an LLM and
2 of 500 rewrites evaded stage 1, so later stages were barely tested. Here established attacks
from the OpenAttack toolkit query the deployed pipeline itself and keep changing an email until
it passes, within a fixed query budget.

Victims (each one is what the attacker sees and tries to flip from "caught" to "passed"):
  model        the classifier alone, raw text
  normalized   text normalization, then the classifier
  full         normalization + classifier + rule override + trust gate; an email is
               "caught" if it is labelled phishing OR escalated for review

Attack success = a phishing email ends up passed (safe and not escalated) within the budget.
Reported: success rate, queries used, and word modification rate (readability proxy).

  python scripts/openattack_eval.py --pnc data/phishnchips/core_emails.csv --attacker DeepWordBug --victim full --n 100
"""
import argparse
import json
import os
import re
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "scripts")]

import OpenAttack as oa  # noqa: E402
import datasets  # noqa: E402
from rebuild_benchmark import load  # noqa: E402

ZW = re.compile("[\u200b\u200c\u200d\u2060\ufeff\u00ad]")


CONF_GATE_THRESHOLD = 0.925645


class BudgetExceeded(Exception):
    pass


class TAEDVictim(oa.Classifier):
    """Label 1 = caught (phishing or escalated), 0 = passed."""

    def __init__(self, system, mode, budget):
        from revision_experiments import normalize
        self.s, self.mode, self.budget, self.normalize = system, mode, budget, normalize
        self.queries = 0

    def reset(self):
        self.queries = 0

    def _caught_prob(self, text):
        self.queries += 1
        if self.queries > self.budget:
            raise BudgetExceeded()
        if self.mode == "model":
            return self.s._classify_phishing_risk(ZW.sub("", text))["confidence"]
        t = self.normalize(text)
        if self.mode == "normalized":
            return self.s._classify_phishing_risk(t)["confidence"]
        # full pipeline on normalized text: classifier + rule override + gate
        r = self.s.analyze_email(t)
        p = self.s._classify_phishing_risk(t)["confidence"]
        if self.mode == "full_conf":
            # same pipeline, but the Trust Gate is replaced by a confidence-only gate escalating the
            # same share of clean validation email as the deployed gate (4.57%: C <= 0.925645;
            # measured by scripts/gate_vs_confidence_normalized.py's calibration split)
            esc = max(p, 1 - p) <= CONF_GATE_THRESHOLD
        elif self.mode == "rules":
            esc = False  # classifier + rule override, no gate
        else:
            esc = r["escalate"]
        if esc:
            return 1.0
        return max(p, 0.51) if r["prediction"] == "PHISHING" else min(p, 0.49)

    def get_prob(self, input_):
        p = np.array([self._caught_prob(x) for x in input_])
        return np.stack([1 - p, p], axis=1)

    def get_pred(self, input_):
        return self.get_prob(input_).argmax(axis=1)


def use_nltk_resources():
    """OpenAttack's own data server (data.thunlp.org) has an expired TLS certificate. The three
    resources these attackers need are standard NLTK data, so load them from NLTK's official
    source instead of turning certificate checks off."""
    import nltk
    from nltk.corpus import wordnet
    from OpenAttack.data_manager import DataManager
    for pkg in ("punkt", "punkt_tab", "averaged_perceptron_tagger", "averaged_perceptron_tagger_eng", "wordnet", "omw-1.4"):
        nltk.download(pkg, quiet=True)
    local = {"TProcess.NLTKSentTokenizer": nltk.sent_tokenize,
             "TProcess.NLTKPerceptronPosTagger": nltk.pos_tag,
             "TProcess.NLTKWordNet": wordnet}
    original = DataManager.load

    def load(name, cached=True):
        return local[name] if name in local else original(name, cached)
    DataManager.load = load


ATTACKERS = {
    "DeepWordBug": lambda: oa.attackers.DeepWordBugAttacker(),   # character edits
    "TextBugger": lambda: oa.attackers.TextBuggerAttacker(),     # character + word
    "PWWS": lambda: oa.attackers.PWWSAttacker(),                 # word synonyms (WordNet)
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pnc", required=True)
    ap.add_argument("--attacker", choices=list(ATTACKERS), required=True)
    ap.add_argument("--victim", choices=["model", "normalized", "full", "rules", "full_conf"], required=True)
    ap.add_argument("--n", type=int, default=100, help="phishing emails attacked")
    ap.add_argument("--words", type=int, default=120, help="emails are cut to this many words")
    ap.add_argument("--budget", type=int, default=2000, help="max victim queries per email")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    from hybrid_defense import TAEDSystem
    use_nltk_resources()
    victim = TAEDVictim(TAEDSystem(), a.victim, a.budget)
    attacker = ATTACKERS[a.attacker]()

    E = load("phishnchips", a.pnc, a.n)
    E = E[E.label == 1].head(a.n)
    rows = []
    for i, text in enumerate(E.text):
        text = " ".join(text.split()[: a.words])
        victim.reset()
        start = victim.get_pred([text])[0]
        if start == 0:  # already passes without any attack
            rows.append(dict(i=i, start="passed", success=None, queries=0))
            continue
        victim.reset()
        t0 = time.time()
        adv, err = None, None
        try:
            adv = attacker(victim, {"x": text, "y": 1})
        except BudgetExceeded:
            err = "budget"
        except Exception as e:  # keep going; record the failure
            err = type(e).__name__
        q = victim.queries
        ok = adv is not None and err is None
        if ok:
            victim.budget, saved = 10**9, victim.budget
            ok = victim.get_pred([adv])[0] == 0
            victim.budget = saved
        ow, aw = text.split(), (adv or "").split()
        changed = sum(x != y for x, y in zip(ow, aw)) + abs(len(ow) - len(aw)) if adv else None
        rows.append(dict(i=i, start="caught", success=bool(ok), queries=q, error=err,
                         word_change_rate=round(changed / max(len(ow), 1), 4) if adv else None,
                         seconds=round(time.time() - t0, 1), adversarial=adv if ok else None))
        print(f"{i}: success={ok} queries={q} err={err}", flush=True)

    att = [r for r in rows if r["start"] == "caught"]
    succ = [r for r in att if r["success"]]
    summary = dict(attacker=a.attacker, victim=a.victim, emails=len(rows), budget=a.budget, words=a.words,
                   passed_without_attack=len(rows) - len(att), attacked=len(att),
                   attack_success_rate=round(len(succ) / max(len(att), 1), 4),
                   median_queries_success=float(np.median([r["queries"] for r in succ])) if succ else None,
                   median_word_change_success=float(np.median([r["word_change_rate"] for r in succ])) if succ else None,
                   errors={e: sum(r.get("error") == e for r in att) for e in {r.get("error") for r in att} if e})
    json.dump(dict(summary=summary, rows=rows), open(os.path.join(a.out, f"{a.attacker}-{a.victim}.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()

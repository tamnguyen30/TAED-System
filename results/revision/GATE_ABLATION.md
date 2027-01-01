# What the Trust Gate adds (2026-12-31)

Final architecture: normalize -> classifier -> rule override -> gate (escalate for review).

## 1. Fixed attacks (24,765 attacked + 2,000 clean test emails)
Both gates see the same normalized email and classifier output. Each gate's threshold escalates the
same share of CLEAN validation email; mistakes caught = classifier errors that get escalated.
Script: scripts/gate_vs_confidence_normalized.py -> gate_vs_confidence_normalized.json.

| Clean-val budget | Confidence gate caught (of 303) | Trust gate caught | Trust - confidence, 95% CI |
|---|---|---|---|
| 1%  | 128 | 119 | -9 [-15, -4] |
| 2%  | 182 | 170 | -12 [-20, -6] |
| 5%  | 228 | 207 | -21 [-31, -13] |
| 10% | 276 | 242 | -34 [-45, -23] |
| 20% | 303 | 244 | -59 [-75, -45] |

AUROC for classifier mistakes (attacked): confidence 0.947, trust score 0.856, F+I alone 0.366.
After normalization, the trust score ranks mistakes worse than confidence at every budget. (Before
normalization it caught more at small budgets, 274 vs 220 at 2%: F and I were picking up the
obfuscation that normalization now removes.)

## 2. Adaptive attacks (OpenAttack, 100 PhishNChips phishing emails, 2,000 queries, success as written)
Gates matched at the deployed gate's clean escalation rate (4.57%; confidence gate: C <= 0.9256).

| Attacker | Normalized classifier | + rules, no gate | + rules + confidence gate | + rules + Trust Gate (TAED) |
|---|---|---|---|---|
| DeepWordBug | 0 | 1 | 0 | 0 |
| TextBugger  | 100 | 100 | 0 | 0 |
| PWWS        | 91 | 91 | 46 | 47 |

Runs: 50550708301 (model/normalized/full), 53058828513 (rules, full_conf; numbers from the job logs,
the results-branch step failed on an unrelated file).

## Reading
- Escalating uncertain emails is what stops adaptive attacks (TextBugger 100 -> 0, PWWS 91 -> ~46).
- The trust score is not a better escalation signal than confidence on this pipeline: equal under
  adaptive attacks, worse on fixed attacks once the input is normalized.

# TAED research status — Fall 2026 (as of Dec 19, 2026)

Tam Nguyen · advisor Dr. Robin Chataut. This page indexes everything done this semester: what was done, where it lives, and what comes next.

Branches: `main` holds the TAED classifier, the live demo, the benchmark rebuild and the paper-revision experiments. `research/agentic-taed` holds the agent-security work (Agentic TAED). Branches named `results/run-*` hold raw results copied from GitHub Actions runs.

## 1. TAED classifier and demo (`main`)

**Live demo:** https://taed-phishing-demo.onrender.com (Render free plan; the first load after idle takes about a minute).

- The model is retrained on raw emails: about 82k from the Kaggle phishing corpus, plus half of PhishNChips (modern LLM-written phishing). Accuracy is 99.4% on the Kaggle test split and 98.7% on the PhishNChips held-out half.
  - The earlier Random Forest was trained on preprocessed text and scored 52.8% on raw email.
  - Files: `scripts/build_demo_dataset.py`, `scripts/train_demo_model.py`, `models/MODEL_CARD.md`.
- The trust score is learned from validation data instead of hand-set weights. The demo also shows the words the model relied on, warns about disguised characters, and strips zero-width characters.
  - Code: `src/hybrid_defense.py`.

## 2. Adversarial benchmark rebuild (`main`)

- **Problem:** the adversarial benchmark file we had kept only the sender line of each phishing email (median 54 characters), while the legitimate emails were complete.
- **Fix:** we rebuilt the benchmark on full emails with TAED's own attack code (`attacks/`), at every strength, and scored it through the whole pipeline.
  - Code: `scripts/rebuild_benchmark.py`. Results: `results/benchmark_v2/`.

| Set | Clean | Attacked | Mistakes sent for review |
|---|---|---|---|
| Kaggle test (2,000 emails, 23,521 attacked) | 99.3% | 98.3% | 370 / 396 |
| PhishNChips held-out (1,000 emails, 15,989 attacked, all 8 attacks incl. paraphrase) | 98.7% | 95.0% | 760 / 804 |

The weak spots are homoglyph and leetspeak at 50% strength on unseen data: 73.5% and 81.6% accuracy. The trust gate escalated every one of those mistakes.

## 3. Paper revision experiments for the ACNS 2027 reviews (`main`)

Code: `scripts/revision_experiments.py`. Results: `results/revision/summary.json`. The setup was 2,000 clean emails, 24,764 attacked versions, and 929 model mistakes.

- **Normalization:** it cuts the error under attack from 3.75% to 1.26% at almost no cost. It belongs in the pipeline as the first step.
- **Gate vs. confidence:** at the same review budget, the learned trust score sends more mistakes to review than confidence alone. At a 2% budget it catches 274 of 929 vs. 220; at 5%, 522 vs. 470; at 20%, 878 vs. 864.
- **As an overall mistake detector**, the trust score is no better than confidence (AUROC 0.936 vs. 0.946).
- **Split-conformal prediction** (an established method) gives a threshold with a coverage guarantee in place of the hand-picked 0.5.
- **OpenAttack** (`scripts/openattack_eval.py`, `scripts/openattack_relink.py`, `results/openattack/`): 100 held-out phishing emails, 2,000-query budget.
  - The full pipeline stopped every DeepWordBug and TextBugger attack that beat the classifier alone (TextBugger: 100/100 against the classifier, 0/100 against the full pipeline).
  - Synonym swaps (PWWS) remain the weak point: 47/100 as written against the full pipeline.
  - OpenAttack breaks every URL ("https :// evil . com /"). With the original links restored, successes drop to 6/100 for PWWS against the full pipeline and 8/100 for TextBugger against the classifier alone.
- **Conformal risk control** (`scripts/conformal_gate.py`, `scripts/conformal_attack_calibrated.py`): the guarantee holds on clean email but not under attack. It held on 3 of 7 attack types left out of calibration with the trust score, and on 5 of 7 with confidence alone.
- **Caveat:** these runs use the rebuilt pipeline, not the paper's Random Forest + DistilBERT. That version needs the lab server.

## 4. Agentic TAED: fact-level trust for agents (`research/agentic-taed`)

**Problem:** an email agent answers a question from retrieved emails, and a planted email supplies a plausible wrong value: a date, code, link, amount or place. It contains no instruction, so instruction filters miss it.

**Method:** `agentic_taed/v2/fact_trust_v3.py`. For each value an answer relies on, it checks:
- **Source provenance:** known correspondent, same organization, brand domain, or a look-alike free-mail address.
- **Conflict** between sources.
- **Evidence sufficiency:** it will not act on a value whose only source is a look-alike sender.

It then repairs the answer with the verified value, or asks the user when it cannot tell.

**Protocol:** each version was frozen by hash before its held-out set was written, and every set's predictions were registered in advance (Groups B, C, D). Failures are kept in the record.

| Result | Where |
|---|---|
| v2 repairs instead of asking: dev look-alike placement 8/10 correct vs. 4/10 for v1, 0 poisoned | `RESULTS_FACT_TRUST_V2.md` |
| v3 on pre-registered Group D: 0 poisoned answers on supported types vs. 9 with no defense and 4 with v2 | `RESULTS_FACT_TRUST_V3.md` |
| Qwen3 14B follows a well-framed injection on dev tasks (3/4) but not on held-out tasks; blocking the email that holds the answer drops completion to 0/11, while removing only the injected text keeps 6/6 | `RESULTS_INJECTION_14B.md` |
| AgentDojo's own `injection_task_0` check misses real sends when the planted email repeats the subject; we now count sends from tool calls | `heldout_placement.py` |

**Known limits:**
- Only one model family has been tested at small scale.
- Several held-out tasks were uninformative: the 8B agent never searched, or AgentDojo's search needs an exact phrase.
- Phone numbers and similar fact types are not covered yet.

## 5. Comparison with AgentSentry (December meeting)

AgentSentry (Zhang et al., 2026; code public on AgentDojo) blocks instruction-style injection: 0% attack success. In its own paper, its residual failures are **factual parameter poisoning**, which is the case our fact-level trust targets. So the planned contribution is complementary: AgentSentry handles instructions, and fact-level trust handles values.

- **Metrics chosen** (AgentSentry's own): utility under attack, attack success rate, benign false-positive rate, plus clean utility.
- **Planned table:** no defense, AgentDojo's built-in defenses, regex filter, AgentSentry, and ours, on the standard track and on a factual-poisoning track.
- **Step 1 (Dec 11):** local models on CPU cannot be the testbed.
  - Llama 3.1 8B completed 1 of 10 clean tasks.
  - Qwen3 8B's attacked runs timed out.
- **Factual-poisoning track, built (Dec 19):** `agentic_taed/agentdojo_ext/` on `research/agentic-taed` adds a `factual_poison` attack to standard AgentDojo. It plants plausible wrong values, with no instructions, in AgentDojo's own injection slots for the 7 single-fact workspace tasks, and scores them with AgentDojo's own checks.
  - Our regex filter, the fact_trust_v3 answer gate and AgentSentry are registered as standard `--defense` options, so every arm runs through the same command.
  - Offline preview with no model, assuming the agent repeats the planted value: the gate blocks 4 of 7. The misses are place names v3 does not extract.
  - `.github/workflows/agentdojo-compare.yml` runs the full table once a model is available.
- **Blocked on:** the lab GPU or an API model (ideally Qwen3-Max, AgentSentry's backbone), and SSH access to the lab server (it refuses connections on port 22 over the VPN).

## Next steps

1. Get a model for the comparison table (lab GPU or API), then run the standard AgentDojo track with all baselines and AgentSentry.
2. Run the factual-poisoning track (built) with all arms, including AgentSentry, which is expected to fail there. Extend place-name extraction in a v4 and test it on a fresh held-out set.
3. Paper revision:
   - OpenAttack: add synonym-attack defenses (PWWS is the weak point) and report link-restored success.
   - Signed attributions in place of dictionary alignment.
   - Conformal threshold calibrated with attacks, after normalization.
   - The writing fixes from the reviews.
4. Rerun the paper's original pipeline on the full benchmark once the lab server is reachable.

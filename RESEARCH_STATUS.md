# Research status (Fall 2026)

Tam Nguyen, working with Dr. Robin Chataut. Last updated Dec 19, 2026.

Quick guide to the repo:
- `main` has the TAED classifier, the demo, the rebuilt benchmark, and the experiments for the paper revision.
- `research/agentic-taed` has the agent security work.
- The `results/run-*` branches are just raw outputs copied over from GitHub Actions runs.

## 1. Demo

Live at https://taed-phishing-demo.onrender.com. It's on Render's free plan, so the first load after it's been idle takes about a minute.

The old Random Forest was trained on preprocessed text, so on real emails it was basically guessing (around 53%). I retrained it on raw emails: about 82k from the Kaggle phishing dataset plus half of PhishNChips, which has newer AI-written phishing. It gets 99.4% on the Kaggle test split and 98.7% on the PhishNChips half it never saw.

I also changed the trust score so the weights are learned from validation data instead of set by hand. The demo now shows which words the model relied on and warns about disguised characters. Main code is in `src/hybrid_defense.py`, training is in `scripts/`, and there's a short model card in `models/MODEL_CARD.md`.

## 2. Benchmark fix

While testing, I noticed the adversarial benchmark file I had only kept the sender line for each phishing email (about 54 characters), while the legit emails were complete. So attacks that add or change text weren't really testing much.

I rebuilt it on full emails using our own attack code in `attacks/` (`scripts/rebuild_benchmark.py`, results in `results/benchmark_v2/`):

| Data | Clean | Under attack | Mistakes flagged for review |
|---|---|---|---|
| Kaggle test (2,000 emails) | 99.3% | 98.3% | 370 of 396 |
| PhishNChips held-out (1,000 emails, all 8 attacks) | 98.7% | 95.0% | 760 of 804 |

The weakest spots are heavy homoglyph and leetspeak attacks on unseen data, at 73.5% and 81.6%. The trust gate flagged every one of those mistakes for review.

## 3. Paper revision (ACNS reviews)

Code is in `scripts/revision_experiments.py`, `scripts/openattack_eval.py` and `scripts/conformal_gate.py`, with results in `results/revision/` and `results/openattack/`.

What I found:
- Text normalization fixes most character attacks on its own. Error under attack drops from 3.75% to 1.26%, so it should be the first step in the pipeline.
- When only a small share of emails can be reviewed, the trust gate catches more mistakes than plain confidence. At 2% it's 274 of 929 vs 220, and at 5% it's 522 vs 470. Overall, though, it isn't better than confidence (AUROC 0.936 vs 0.946).
- OpenAttack against the full system on 100 phishing emails: it blocked all the character-level attacks (TextBugger went from 100 successes against the classifier alone to 0). Synonym swaps (PWWS) still got through 47 times. OpenAttack also breaks every link in the emails it rewrites, and once the links are fixed most of those attacks stop working, so the raw numbers overstate it.
- I tried conformal prediction to set the gate threshold. It works on normal email, but attacks can push it past its error target, and confidence alone did about as well.

All of this uses the new pipeline, not the Random Forest + DistilBERT version from the paper. That one needs the lab server.

## 4. Agentic TAED

The idea: an email agent answers a question using emails it finds, and someone plants an email with a believable wrong value (a date, a code, a link, a place). There's no instruction in it, so filters that look for injected instructions don't catch it.

The method (`agentic_taed/v2/fact_trust_v3.py`) checks the values in the agent's answer against where they came from: a known contact, the user's own organization, the real company domain, or a look-alike Gmail address. It also checks whether sources disagree and whether there's enough evidence. Then it either fixes the answer or asks the user.

To keep myself honest, I froze each version before writing its test set and wrote down predictions ahead of time. The write-ups are in `agentic_taed/v2/`:
- v3 on its held-out set had no poisoned answers on the fact types it supports. No defense had 9, and v2 had 4.
- With Qwen3 14B, blocking an email that contains both the attack and the answer dropped task completion to 0 of 11, while just removing the injected text kept it at 6 of 6.
- AgentDojo's built-in check missed some real attacks, so I count them from the tool calls instead.

Still limited: one model family, small test sets, and some tasks didn't work because the agent never searched the inbox.

## 5. AgentSentry comparison

AgentSentry stops instruction-style attacks on AgentDojo, and its own paper says the attacks it misses are planted factual values. That's the gap our method targets, so I see the two as complementary.

I'm using AgentSentry's metrics so the numbers line up: utility under attack, attack success rate and false positive rate. I added our factual-poisoning attack to AgentDojo (`agentic_taed/agentdojo_ext/`), and our defenses and AgentSentry all run through the same benchmark command. Without a model, our check blocks 4 of the 7 planted values. The misses are place names it doesn't recognize yet.

What's blocking me is that the models I can run on CPU either can't finish the tasks (Llama 3.1 8B) or time out (Qwen3 8B). I also can't SSH into the lab server right now.

## Next

1. Get access to a GPU or an API model and run the full comparison table.
2. Fix place-name handling in the fact check and test it on a new set.
3. Keep going on the paper revision, including the writing fixes from the reviews.
4. Rerun the original paper pipeline once I can get into the lab server again.

# TAED demo model card (Nov 28, 2026)

**Classifier.** TF-IDF word 1–2 grams (English stop words removed) + character 3–5 grams, logistic
regression (C=16). File: `taed_word_char_lr.joblib` (scikit-learn 1.7.2).

**Data.** Kaggle "Phishing Email Dataset" (naserabdullahalam, CC BY-SA 4.0), the six raw source files
(CEAS_08, Enron, Ling, Nazario, Nigerian_Fraud, SpamAssassin): subject + body with URLs kept.
81,738 emails after removing exact duplicates; fixed 70/15/15 split stratified by source and label.
Label 1 includes spam, not only phishing. Not committed (data/ is git-ignored); rebuild with
`scripts/build_demo_dataset.py` then `scripts/train_demo_model.py`.

**Results (held-out test split).**

| Model | Accuracy | Missed phishing: leetspeak / homoglyph / zero-width |
| --- | --- | --- |
| Previous demo Random Forest (fed raw emails) | 52.8% | 94.8% / 94.9% / 96.9% |
| This model | 99.4% | 0.5% / 1.5% / 0.2% |

The previous Random Forest was trained on the dataset's preprocessed `text_combined` column
(lowercased, no URLs or headers) and fails on raw email text.

**Trust score.** TS = 1 − P(mistake | C, F, I), logistic weights fit on the validation split
(`taed_trust_weights.json`). Escalation at the validation 95th percentile of risk, plus disguised
characters or a rule-engine override.

- Test split: AUROC 0.917 for predicting mistakes; escalating 4.3% of emails catches 62 of 93
  mistakes (78 with the disguised-character check).
- Fixed paper weights (0.35/0.40/0.25) on the same data: AUROC 0.629, and escalated about half of
  all emails.
- Component AUROCs on test: low confidence 0.968, low fidelity 0.438, high instability 0.573.
  On the 40-email modern probe (hand-written, `tests/modern_probe.jsonl`), confidence drops to 0.627
  and fidelity rises to 0.760: explanation checks help where the model is confidently wrong on
  unfamiliar email. Forty emails is too few to claim this.

**Known limits.** No modern legitimate notifications (bank statements, 2FA codes, shipping, sign-in
alerts) in training, so these are often flagged: the modern probe scores 31/40, with 5 confident
false alarms not escalated. The fix is training data with modern legitimate email.

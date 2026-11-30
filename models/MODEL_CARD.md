# TAED demo model card (Nov 30, 2026)

**Classifier.** TF-IDF word 1–2 grams (English stop words removed) + character 3–5 grams, logistic
regression (C=16). File: `taed_word_char_lr.joblib` (scikit-learn 1.7.2).

**Data.** Half of PhishNChips (AreLit/PhishNChips `core_emails.csv`, MIT; 1,000 of 2,000 LLM-written
emails whose phishing signal is mainly the link), plus Kaggle "Phishing Email Dataset" (naserabdullahalam, CC BY-SA 4.0), the six raw source files
(CEAS_08, Enron, Ling, Nazario, Nigerian_Fraud, SpamAssassin): subject + body with URLs kept.
81,738 emails after removing exact duplicates; fixed 70/15/15 split stratified by source and label.
Label 1 includes spam, not only phishing. Not committed (data/ is git-ignored); rebuild with
`scripts/build_demo_dataset.py` then `scripts/train_demo_model.py`.

**Results (held-out test split).**

| Model | Accuracy | Missed phishing: leetspeak / homoglyph / zero-width |
| --- | --- | --- |
| Previous demo Random Forest (fed raw emails) | 52.8% | 94.8% / 94.9% / 96.9% |
| Kaggle-only word+char model (Nov 28) | 99.4% | 0.5% / 1.5% / 0.2% |
| This model (+ half of PhishNChips) | 99.4% | see Nov 28 row; character features unchanged |

PhishNChips held-out half (500 phishing, 500 legitimate): Kaggle-only model 53.7% accuracy (missed
443/500 link-only phishing); this model 98.7% (missed 12/500, flagged 1/500 legitimate). These emails
are AI-generated, so treat this as a check on link-based phishing, not as real-world accuracy.

The previous Random Forest was trained on the dataset's preprocessed `text_combined` column
(lowercased, no URLs or headers) and fails on raw email text.

**Trust score.** TS = 1 − P(mistake | C, F, I), logistic weights fit on the validation split
(`taed_trust_weights.json`). Escalation at the validation 95th percentile of risk, plus disguised
characters or a rule-engine override.

- Test split: AUROC 0.932 for predicting mistakes; escalating 4.1% of emails catches 68 of 96
  mistakes (refit Nov 30 for this model).
- Fixed paper weights (0.35/0.40/0.25) on the same data: AUROC 0.629, and escalated about half of
  all emails.
- Component AUROCs on test: low confidence 0.968, low fidelity 0.438, high instability 0.573.
  On the 40-email modern probe (hand-written, `tests/modern_probe.jsonl`), confidence drops to 0.627
  and fidelity rises to 0.760: explanation checks help where the model is confidently wrong on
  unfamiliar email. Forty emails is too few to claim this.

**Known limits.** No modern legitimate notifications (bank statements, 2FA codes, shipping, sign-in
alerts) in training, so these are often flagged: the modern probe scores about 30/40 (9 legitimate
flagged), unchanged by PhishNChips, whose legitimate emails are workplace messages, not notifications. The fix is training data with modern legitimate email.

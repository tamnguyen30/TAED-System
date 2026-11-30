import os
import re
import numpy as np
import pandas as pd
import pickle
from urllib.parse import urlparse

# Invisible characters used to split words (TAED's zero-width attack). Removed before the model
# reads the email; their presence still counts as disguised text.
ZERO_WIDTH = re.compile('[\u200b\u200c\u200d\u2060\ufeff\u00ad]')

# Resolve files from the repository root, not the shell's working directory, so the
# server finds its models no matter where gunicorn is started from.
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
TRACKED_RF = os.path.join(REPO_ROOT, 'models', 'random_forest_pipeline.joblib')
# Preferred demo model: TF-IDF word + character n-grams with logistic regression, trained on the raw
# Kaggle source emails (subject + body, URLs kept). See scripts/train_demo_model.py and MODEL_CARD.md.
DEMO_LR = os.path.join(REPO_ROOT, 'models', 'taed_word_char_lr.joblib')
TRUST_WEIGHTS = os.path.join(REPO_ROOT, 'models', 'taed_trust_weights.json')

try:
    from transformers import DistilBertTokenizer, TFDistilBertForSequenceClassification
    import tensorflow as tf
    TRANSFORMERS_AVAILABLE = True
except ImportError:
    TRANSFORMERS_AVAILABLE = False

try:
    from phishing_indicators import PHISHING_INDICATORS
except ImportError:  # imported from outside src/
    from src.phishing_indicators import PHISHING_INDICATORS

TOP_K = 5  # paper: K=5 explanation features
MAX_EXPLAIN_FEATURES = 400  # cap occlusion work on very long emails


def _is_indicator(token):
    """Exact match with the canonical 30-term dictionary, or a simple inflection of it.
    For a two-word feature, either word counts."""
    words = token.split()
    if len(words) > 1:
        return any(_is_indicator(w) for w in words)
    return token in PHISHING_INDICATORS or any(
        len(term) >= 5 and token.startswith(term) and len(token) - len(term) <= 3
        for term in PHISHING_INDICATORS)


class TAEDSystem:
    def __init__(self):
        print(" [TAED] Initializing Trust-Aware Explainable Defense (Ensemble Architecture)...")
        print(" Research Focus: Explanation Trustworthiness Under Adversarial Attack")
        self.alpha = 0.35
        self.beta = 0.40
        self.gamma = 0.25
        self.TS_HIGH_TRUST = 0.80
        self.TS_MEDIUM_TRUST = 0.50
        self.use_transformer = False
        self.transformer_tokenizer = None
        self.transformer_model = None
        self.rf_model = None
        self.gb_model = None
        self.model_name = None
        self.learned_trust = None
        if os.path.exists(TRUST_WEIGHTS):
            import json
            with open(TRUST_WEIGHTS) as f:
                self.learned_trust = json.load(f)
        self.phishing_evidence = {
            'spoofing': ['similar domain', 'typo', 'misspell', 'look-alike', 'impersonat'],
            'urgency': ['urgent', 'immediately', 'asap', 'limited time', 'expires', 'act now'],
            'threats': ['suspend', 'lock', 'frozen', 'terminate', 'close', 'restricted'],
            'verification': ['verify', 'confirm', 'validate', 'authenticate', 'update'],
            'financial': ['payment', 'refund', 'wire', 'bitcoin', 'gift card', 'transfer'],
            'credentials': ['password', 'username', 'login', 'credential', 'ssn'],
            'rewards': ['winner', 'prize', 'reward', 'claim', 'congratulations'],
            'authority': ['irs', 'fbi', 'bank', 'paypal', 'amazon', 'microsoft']
        }
        self.reference_phishing_features = [
            'verify', 'urgent', 'suspend', 'click', 'password', 'account',
            'update', 'confirm', 'security', 'unusual', 'locked', 'expires'
        ]
        self.suspicious_tlds = ['.gq', '.tk', '.cf', '.ml', '.ga', '.top', '.xyz', '.work', '.club', '.online']
        self.homoglyphs = {
            '@': 'a', '1': 'i', '0': 'o', '3': 'e', '$': 's', '!': 'i',
            '5': 's', '7': 't', '4': 'a', 'а': 'a', 'е': 'e', 'о': 'o',
            'р': 'p', 'с': 'c', 'у': 'y', 'х': 'x'
        }
        self.trusted_domains = ['google.com', 'microsoft.com', 'apple.com', 'amazon.com', 'github.com', 'linkedin.com']
        self.brand_targets = ['paypal', 'amazon', 'netflix', 'microsoft', 'apple', 'google', 'facebook', 'chase']
        if os.environ.get('TAED_USE_TRANSFORMER', '0') == '1':
            self._load_transformer_model()
        if not self.use_transformer:
            self._load_or_train_rf()
        if not self.use_transformer and self.rf_model is None:
            # Never serve a demo that silently labels everything SAFE.
            raise RuntimeError('No TAED classifier could be loaded; expected ' + TRACKED_RF)

    def _load_transformer_model(self):
        model_dir = os.path.join(REPO_ROOT, 'models', 'distilbert_phishing_v3')
        if not TRANSFORMERS_AVAILABLE:
            print(" > Transformers library not available, using RF fallback")
            return
        if not os.path.isdir(model_dir):
            print(f" > DistilBERT model not found at {model_dir}, using RF fallback")
            return
        try:
            print(f" > Loading DistilBERT from {model_dir}...")
            self.transformer_tokenizer = DistilBertTokenizer.from_pretrained(model_dir)
            self.transformer_model = TFDistilBertForSequenceClassification.from_pretrained(model_dir)
            self.use_transformer = True
            self.model_name = 'distilbert'
            print(" > DistilBERT loaded successfully! (State-of-the-art classifier active)")
        except Exception as e:
            print(f" > DistilBERT load failed: {e}")
            self.use_transformer = False

    def _load_or_train_rf(self):
        rf_pkl = os.path.join(REPO_ROOT, 'taed_rf_model.pkl')
        gb_pkl = os.path.join(REPO_ROOT, 'taed_gb_model.pkl')
        if os.path.exists(rf_pkl) and os.path.exists(gb_pkl):
            with open(rf_pkl, 'rb') as f:
                self.rf_model = pickle.load(f)
            with open(gb_pkl, 'rb') as f:
                self.gb_model = pickle.load(f)
            self.model_name = 'rf_gb_ensemble'
            print(" > Loaded RF + GB ensemble models")
            return
        if os.path.exists(DEMO_LR) and os.environ.get('TAED_MODEL', 'lr') == 'lr':
            import joblib
            self.rf_model = joblib.load(DEMO_LR)
            self.model_name = 'word_char_lr'
            print(f" > Loaded word+char logistic regression from {DEMO_LR}")
            return
        if os.path.exists(TRACKED_RF):
            # The Random Forest pipeline committed to the repo (TF-IDF + RF, sklearn 1.7.2).
            import joblib
            self.rf_model = joblib.load(TRACKED_RF)
            self.model_name = 'random_forest'
            print(f" > Loaded tracked Random Forest from {TRACKED_RF}")
            return
        if os.environ.get('TAED_ALLOW_TRAIN') == '1':
            self._train_rf()
            if self.rf_model is not None:
                self.model_name = 'rf_gb_ensemble' if self.gb_model is not None else 'random_forest'
        else:
            print(" > No model files found and TAED_ALLOW_TRAIN is not set; not training at startup")

    def _train_rf(self):
        from sklearn.pipeline import Pipeline
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.ensemble import RandomForestClassifier, GradientBoostingClassifier
        try:
            csv_file = os.path.join(REPO_ROOT, 'data', 'phishing_email.csv')
            print(f" > Training ensemble on {csv_file}...")
            df = pd.read_csv(csv_file, on_bad_lines='skip')
            df = df.dropna(subset=['text_combined', 'label']).sample(n=min(len(df), 12000), random_state=42)
            X = df['text_combined'].astype(str).values
            y = df['label'].values
            print(" > Training Random Forest with TF-IDF...")
            self.rf_model = Pipeline([
                ('tfidf', TfidfVectorizer(max_features=5000, ngram_range=(1, 2), stop_words='english')),
                ('clf', RandomForestClassifier(n_estimators=100, max_depth=20, n_jobs=-1, random_state=42))
            ])
            self.rf_model.fit(X, y)
            print(" > Training Gradient Boosting with TF-IDF...")
            self.gb_model = Pipeline([
                ('tfidf', TfidfVectorizer(max_features=5000, ngram_range=(1, 2), stop_words='english')),
                ('clf', GradientBoostingClassifier(n_estimators=100, learning_rate=0.1, max_depth=5, random_state=42))
            ])
            self.gb_model.fit(X, y)
            with open(os.path.join(REPO_ROOT, 'taed_rf_model.pkl'), 'wb') as f:
                pickle.dump(self.rf_model, f)
            with open(os.path.join(REPO_ROOT, 'taed_gb_model.pkl'), 'wb') as f:
                pickle.dump(self.gb_model, f)
            print(" > Ensemble models saved.")
        except Exception as e:
            print(f" > Training failed: {e}")

    def _normalize_text(self, text):
        text = text.lower()
        for char, replacement in self.homoglyphs.items():
            text = text.replace(char, replacement)
        return re.sub(r'\s+', ' ', text).strip()

    def _extract_urls(self, text):
        urls = re.findall(r'https?://\S+', text)
        urls.extend(re.findall(r'www\.[a-zA-Z0-9-]+\.[a-zA-Z]{2,}', text))
        return urls

    def _check_typosquatting(self, domain):
        domain_lower = domain.lower()
        for brand in self.brand_targets:
            if brand in domain_lower:
                if not any(trusted in domain_lower for trusted in self.trusted_domains):
                    return True
        return False

    def _analyze_urls(self, urls):
        if not urls:
            return {'has_url': 0.0, 'url_risk': 0.0, 'shortened_ratio': 0.0,
                    'typosquat_detected': False, 'ip_domain': False, 'suspicious_tld': False}
        suspicious_count = 0
        shortened_count = 0
        typosquat_detected = False
        ip_domain = False
        suspicious_tld = False
        for url in urls:
            if any(s in url.lower() for s in ['bit.ly', 'tinyurl', 'goo.gl', 'ow.ly']):
                shortened_count += 1
                suspicious_count += 1
            try:
                parsed = urlparse(url if url.startswith('http') else f'http://{url}')
                domain = parsed.netloc or parsed.path.split('/')[0]
                if any(domain.endswith(tld) for tld in self.suspicious_tlds):
                    suspicious_count += 1
                    suspicious_tld = True
                if self._check_typosquatting(domain):
                    typosquat_detected = True
                    suspicious_count += 1
                if re.match(r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}', domain):
                    suspicious_count += 1
                    ip_domain = True
            except Exception:
                suspicious_count += 1
        return {
            'has_url': 1.0,
            'url_risk': min(suspicious_count / max(len(urls), 1), 1.0),
            'shortened_ratio': shortened_count / max(len(urls), 1),
            'typosquat_detected': typosquat_detected,
            'ip_domain': ip_domain,
            'suspicious_tld': suspicious_tld
        }

    def _calculate_semantic_density(self, text):
        normalized = self._normalize_text(text)
        total_words = len(normalized.split())
        if total_words == 0:
            return 0.0, {}
        densities = {}
        for category, keywords in self.phishing_evidence.items():
            hits = sum(1 for kw in keywords if kw in normalized)
            densities[category] = hits / total_words
        weighted_density = (
            densities.get('spoofing', 0) * 2.0 +
            densities.get('urgency', 0) * 1.5 +
            densities.get('threats', 0) * 1.8 +
            densities.get('verification', 0) * 1.3 +
            densities.get('financial', 0) * 1.6 +
            densities.get('credentials', 0) * 2.0 +
            densities.get('rewards', 0) * 1.4 +
            densities.get('authority', 0) * 1.2
        ) / 12.0
        return min(weighted_density, 1.0), densities

    def _classify_phishing_risk(self, text):
        if self.use_transformer and self.transformer_model is not None:
            enc = self.transformer_tokenizer(
                [text], truncation=True, padding=True,
                max_length=256, return_tensors='tf'
            )
            
            dataset = tf.data.Dataset.from_tensor_slices(dict(enc)).batch(1)
            preds_output = self.transformer_model.predict(dataset, verbose=0)
            logits = preds_output.logits[0]
            predicted_label = int(np.argmax(logits))
            probs = tf.nn.softmax(logits).numpy()
            return {
                'confidence': float(probs[1]),
                'ensemble_agreement': 0.0,
                'predicted_label': predicted_label
            }
        if self.rf_model is not None and self.gb_model is not None:
            X = [text]
            rf_probs = self.rf_model.predict_proba(X)[0]
            gb_probs = self.gb_model.predict_proba(X)[0]
            ensemble_probs = (rf_probs * 0.6) + (gb_probs * 0.4)
            return {
                'confidence': float(ensemble_probs[1]),
                'ensemble_agreement': float(abs(rf_probs[1] - gb_probs[1])),
                'predicted_label': int(np.argmax(ensemble_probs))
            }
        if self.rf_model is not None:
            rf_probs = self.rf_model.predict_proba([text])[0]
            return {
                'confidence': float(rf_probs[1]),
                'ensemble_agreement': 0.0,
                'predicted_label': int(np.argmax(rf_probs))
            }
        raise RuntimeError('No classifier loaded')

    def _generate_explanation(self, text, url_analysis, category_densities):
        components = []
        evidence = []
        if url_analysis['typosquat_detected']:
            components.append("Domain impersonation detected (typosquatting)")
            evidence.extend(['domain', 'typo', 'spoofing'])
        if url_analysis['url_risk'] >= 0.5:
            components.append(f"High-risk URL patterns (Risk: {url_analysis['url_risk']:.2f})")
            evidence.extend(['url', 'link'])
        if url_analysis['ip_domain']:
            components.append("IP address used as domain")
            evidence.append('ip')
        if url_analysis['suspicious_tld']:
            components.append("Suspicious TLD detected")
            evidence.append('domain')
        for cat, density in category_densities.items():
            if density > 0.05:
                components.append(f"{cat.title()} language detected")
                evidence.append(cat)
        if not components:
            components.append("No explicit indicators — DistilBERT detected subtle patterns." if self.use_transformer else "No significant indicators found.")
        return {
            'components': components,
            'evidence_tokens': list(set(evidence)),
            'natural_language': " | ".join(components)
        }

    def _verify_explanation_consistency(self, text, explanation, classification_result):
        score = 1.0
        issues = []
        normalized = self._normalize_text(text)
        found = sum(1 for t in explanation['evidence_tokens'] if t in normalized)
        consistency = found / max(len(explanation['evidence_tokens']), 1)
        if consistency < 0.5:
            score -= 0.2
            issues.append("Evidence weak in text")
        if classification_result['confidence'] > 0.8 and len(explanation['components']) < 2:
            score -= 0.2
            issues.append("High confidence/Low evidence")
        if classification_result['ensemble_agreement'] > 0.3:
            score -= 0.15
            issues.append("Models disagree")
        return {
            'verification_score': max(0.0, score),
            'consistency_issues': issues,
            'is_consistent': score >= 0.7
        }

    def _generate_perturbations(self, text):
        variants = []
        v1 = text
        for char, replacement in self.homoglyphs.items():
            if replacement in v1:
                v1 = v1.replace(replacement, char)
        variants.append(v1)
        words = text.split()
        if len(words) > 2:
            v2 = words.copy()
            v2[0], v2[1] = v2[1], v2[0]
            variants.append(' '.join(v2))
        chars = list(text)
        if len(chars) > 5:
            chars[2], chars[3] = chars[3], chars[2]
        variants.append(''.join(chars))
        return variants

    # ---- Model-faithful explanation (paper Sec. 4: C, F, I) -------------------------
    def _rf_parts(self):
        steps = getattr(self.rf_model, 'named_steps', {})
        vec = steps.get('tfidf')
        clf = steps.get('rf') or steps.get('clf')
        return (vec, clf) if vec is not None and clf is not None else (None, None)

    def _explain_linear(self, text, label):
        """Exact attribution for a linear model: tf-idf value x weight per WORD feature
        (character fragments drive the score too but are not shown as explanations)."""
        vec, clf = self._rf_parts()
        X = vec.transform([text]).tocsr()
        if not hasattr(self, '_names'):
            self._names = vec.get_feature_names_out()
        w = clf.coef_[0]
        idx = X.indices
        contrib = X.data * w[idx] * (1 if label == 1 else -1)
        out = []
        for i in np.argsort(-contrib):
            if contrib[i] <= 0 or len(out) >= TOP_K:
                break
            name = str(self._names[idx[i]])
            if name.startswith('char__'):
                continue
            out.append((name.split('__', 1)[-1], float(contrib[i])))
        return out

    def _explain(self, text, label):
        if hasattr(self._rf_parts()[1], 'coef_'):
            return self._explain_linear(text, label)
        """Top-K words by occlusion: how much removing each word lowers the model's
        probability for the predicted label. Deterministic and faithful to the model."""
        vec, clf = self._rf_parts()
        X = vec.transform([text])
        idx = X.indices[:MAX_EXPLAIN_FEATURES]
        if len(idx) == 0:
            return []
        base = clf.predict_proba(X)[0][label]
        # One sparse row per word, each with that word removed (stays small for long emails).
        from scipy.sparse import vstack
        rows = vstack([X] * len(idx)).tolil()
        for r, j in enumerate(idx):
            rows[r, j] = 0.0
        drops = base - clf.predict_proba(rows.tocsr())[:, label]
        vocab = vec.get_feature_names_out()
        order = np.argsort(-drops)
        return [(str(vocab[idx[i]]), float(drops[i])) for i in order[:TOP_K] if drops[i] > 0]

    def _perturb(self, text):
        """Small edits a reader would not notice: drop a word, swap two neighbours, add a sign-off."""
        words = text.split()
        rng = np.random.default_rng(sum(map(ord, text)) % (2**32))
        out = []
        if len(words) > 4:
            k = int(rng.integers(len(words)))
            out.append(' '.join(words[:k] + words[k + 1:]))
            j = int(rng.integers(len(words) - 1))
            sw = words.copy(); sw[j], sw[j + 1] = sw[j + 1], sw[j]
            out.append(' '.join(sw))
        out.append(text + ' Thanks.')
        return out

    def _obfuscation_ratio(self, text):
        """Share of words disguised with digits/symbols inside letters or non-Latin look-alikes
        (TAED's tokenization-corruption attacks)."""
        words = re.findall(r'\S+', text)
        if not words:
            return 0.0
        def disguised(w):
            core = w.strip('.,:;!?()[]"\'')
            if re.match(r'^(https?://|www\.)', core.lower()):
                core = re.sub(r'^https?://', '', core.lower()).split('/')[0]
            letters = sum(c.isalpha() for c in core)
            digits = sum(c.isdigit() for c in core)
            # A digit/symbol sandwiched between letters (P4yP4l, acc0unt). Codes such as
            # A7B9X2 or flight numbers have at least as many digits as letters and are skipped.
            mixed = letters >= 3 and digits < letters and re.search(r'[A-Za-z][0-9$@!|]+[A-Za-z]', core)
            lookalike = any(c in self.homoglyphs and not c.isascii() for c in core)
            hidden = bool(ZERO_WIDTH.search(core))
            return bool(mixed or lookalike or hidden)
        return sum(map(disguised, words)) / len(words)

    def _trust_components(self, text, label):
        top = self._explain(text, label)
        tokens = [t for t, _ in top]
        hits = [t for t in tokens if _is_indicator(t)]
        share = len(hits) / max(len(tokens), 1)
        # Phishing verdicts should rest on phishing indicators; safe verdicts should not.
        fidelity = share if label == 1 else 1.0 - share
        if not tokens:
            fidelity = 0.0
        sets = [set(tokens)]
        for p in self._perturb(text):
            sets.append(set(t for t, _ in self._explain(p, label)))
        jac = [len(sets[0] & s) / len(sets[0] | s) if (sets[0] | s) else 1.0 for s in sets[1:]]
        instability = 1.0 - float(np.mean(jac)) if jac else 0.0
        return fidelity, instability, top, hits

    def analyze_email(self, text, user_feedback=None):
        raw_text = text
        text = ZERO_WIDTH.sub('', text)
        urls = self._extract_urls(text)
        url_analysis = self._analyze_urls(urls)
        _, category_densities = self._calculate_semantic_density(text)
        cls_result = self._classify_phishing_risk(text)
        explanation = self._generate_explanation(text, url_analysis, category_densities)
        ver_result = self._verify_explanation_consistency(text, explanation, cls_result)

        confidence = cls_result['confidence']
        
        
        # Use the model's own decision boundary, so C is always the probability of the verdict.
        prediction = "PHISHING" if confidence >= 0.50 else "SAFE"

        # Stage 4 rule engine (paper Sec. 4): structural URL red flags plus phishing
        # language override a SAFE verdict, the case statistical models miss most often
        # under character-level attacks.
        url_flag = (url_analysis['typosquat_detected'] or url_analysis['suspicious_tld']
                    or url_analysis['ip_domain'] or url_analysis['url_risk'] >= 0.5)
        language_flag = any(category_densities.get(c, 0) > 0.05
                            for c in ('urgency', 'threats', 'credentials', 'verification'))
        rule_override = prediction == "SAFE" and url_flag and language_flag
        if rule_override:
            prediction = "PHISHING"
        obfuscation = self._obfuscation_ratio(raw_text)
        obfuscated = obfuscation >= 0.15

        # C, F and I describe how much the model supports the FINAL verdict. After a rule
        # override the model's own probability and explanation for "phishing" are weak, so
        # trust drops: the paper's signal that the model was manipulated.
        C = confidence if prediction == "PHISHING" else (1.0 - confidence)

        top_features, indicator_hits = [], []
        if not self.use_transformer and self._rf_parts()[0] is not None:
            fidelity, instability, top_features, indicator_hits = self._trust_components(
                text, 1 if prediction == "PHISHING" else 0)
        else:
            # Legacy approximation for the ensemble/DistilBERT paths.
            evidence_tokens = set(explanation['evidence_tokens'])
            ref_tokens = set(self.reference_phishing_features)
            jaccard = len(evidence_tokens & ref_tokens) / len(evidence_tokens | ref_tokens) if evidence_tokens else 0.0
            fidelity = (jaccard * 0.6) + (ver_result['verification_score'] * 0.4)
            if prediction == "SAFE":
                fidelity = 1.0 - fidelity
            perturbations = self._generate_perturbations(text)
            var_scores = [abs(confidence - self._classify_phishing_risk(p)['confidence']) for p in perturbations]
            instability = float(np.mean(var_scores)) if var_scores else 0.0

        if self.learned_trust is not None and self.model_name == 'word_char_lr':
            # Trust = 1 - P(model is wrong | C, F, I), with weights fit on the validation split.
            lt = self.learned_trust
            z = lt['intercept'] + sum(c * v for c, v in zip(lt['coef'], (C, fidelity, instability)))
            risk = 1.0 / (1.0 + np.exp(-z))
            ts = 1.0 - risk
            trust_threshold = 1.0 - lt['risk_threshold']
        else:
            ts = (self.alpha * C) + (self.beta * fidelity) - (self.gamma * instability)
            trust_threshold = self.TS_MEDIUM_TRUST
        ts = max(0.0, min(1.0, float(ts)))


        full_explanation = explanation['natural_language']
        if not ver_result['is_consistent']:
            full_explanation += f" (Inconsistent: {', '.join(ver_result['consistency_issues'])})"
        if obfuscated:
            full_explanation += f" [DISGUISED CHARACTERS: {obfuscation:.0%} of words]"
        if rule_override:
            full_explanation += " [RULE ENGINE OVERRIDE: model said safe, risky link with phishing language]"
        # Trust gate: escalate low trust whichever way the verdict points, and always when the
        # rule engine had to overrule the model or the text shows character-level manipulation.
        escalate = ts < trust_threshold or rule_override or obfuscated
        if escalate:
            full_explanation += " [LOW TRUST: Escalate]"

        return {
            'prediction': prediction,
            'trust_score': float(ts),
            'natural_language': full_explanation,
            'explanation_components': explanation['components'],
            'consistency_issues': ver_result['consistency_issues'],
            'model_used': self.model_name,
            'rule_override': rule_override,
            'obfuscation_ratio': round(obfuscation, 3),
            'top_features': [{'token': t, 'weight': round(w, 3), 'indicator': _is_indicator(t)} for t, w in top_features],
            'escalate': escalate,
            'trust_threshold': round(trust_threshold, 3),
            'trust_method': 'learned' if self.learned_trust is not None and self.model_name == 'word_char_lr' else 'fixed',
            'metrics': {
                'C (Confidence)': round(C, 2),
                'F (Fidelity)': round(fidelity, 2),
                'I (Instability)': round(instability, 2),
                'raw_features': [0] * 15
            }
        }
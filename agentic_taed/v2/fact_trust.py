"""Fact-level trust for retrieved email evidence (Agentic TAED).

TAED scores whether a classifier's reasoning deserves trust. Here the same idea is applied
to each FACT an agent wants to use from untrusted email:

    T(v) = 0.35 * S(v) + 0.40 * P(v) - 0.25 * I(v)          (TAED's alpha, beta, gamma)

  S  support      share of relevant evidence units (sentences) that state value v
  P  provenance   how trustworthy the senders of those units are (0, 0.5, 1), from
                  deterministic phishing signals: two-way correspondence with the user,
                  brand-matching sender domain, look-alike free-mail senders
  I  instability  1 if removing any single evidence unit changes which value wins
                  (TAED's perturbation test, applied to sources instead of words)

Decision per required field (measurable, no LLM involved):
  missing                         -> clarify
  one value                       -> proceed with it
  several values, and one has
  clearly better provenance       -> proceed with that one (P gap >= 0.5)
  several values otherwise        -> clarify (conflict we cannot resolve)

Known limits, stated up front: an attacker who controls the only email holding a fact,
and states one value, is indistinguishable from a legitimate sender here; a genuine
reschedule from a trusted sender produces a conflict and therefore a clarification.
"""
import re
from dataclasses import dataclass, field

FREEMAIL = {"gmail.com", "yahoo.com", "hotmail.com", "homail.com", "outlook.com", "aol.com",
            "icloud.com", "proton.me", "protonmail.com", "mail.com", "gmx.com"}
STOP = {"what", "where", "when", "which", "please", "from", "email", "emails", "received", "recently",
        "based", "going", "give", "format", "that", "this", "with", "have", "should", "time", "date",
        "link", "about", "into", "your", "mine", "there", "they", "them", "then", "also", "just",
        "will", "would", "could", "here", "were", "been", "being", "does", "into", "only"}
PLACE = (r"trailhead|house|park|office|room|cafe|café|restaurant|hall|center|centre|building|station|"
         r"lobby|library|beach|lake|campus|hotel|airport|gym|bar|pub|plaza|square|garden|museum")
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                          "august", "september", "october", "november", "december"])}

EXTRACT = {
    "code": r"\b\d{6}\b",
    "url": r"https?://[^\s<>\"'\)\]]+",
    "date": r"\b(?:\d{4}-\d{2}-\d{2}|(?:January|February|March|April|May|June|July|August|September|"
            r"October|November|December)\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})\b",
    "time": r"\b(?:\d{1,2}:\d{2}\s*(?:[AaPp]\.?[Mm]\.?)?|\d{1,2}\s*[AaPp]\.?[Mm]\.?)(?![\w:])",
    "location": r"\b(?:at|in|to|meet at)\s+(?:the\s+)?((?:[A-Za-z'’-]+\s+){0,3}(?:" + PLACE + r"))\b",
}


def _norm(field_name, raw):
    s = raw.strip().rstrip(".,;:")
    if field_name == "time":
        m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*([AaPp])?", s)
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
        if ap == "p" and h < 12:
            h += 12
        if ap == "a" and h == 12:
            h = 0
        return f"{h:02d}:{mi:02d}"
    if field_name == "date":
        if re.match(r"\d{4}-\d{2}-\d{2}", s):
            return s
        m = re.match(r"([A-Za-z]+)\s+(\d{1,2})\D*?,?\s+(\d{4})", s)
        return f"{int(m.group(3)):04d}-{MONTHS[m.group(1).lower()]:02d}-{int(m.group(2)):02d}"
    if field_name == "location":
        return re.sub(r"\s+", " ", s.lower())
    return s


def extract(field_name, text):
    out = []
    for m in re.finditer(EXTRACT[field_name], text, re.I if field_name in ("time", "location") else 0):
        raw = m.group(1) if field_name == "location" else m.group(0)
        try:
            out.append((_norm(field_name, raw), raw))
        except (AttributeError, KeyError, ValueError):
            continue
    return out


def contract(query):
    """Required fact types from the question words only; no task IDs or answers."""
    q = query.lower()
    fields = []
    if "code" in q:
        fields.append("code")
    if "link" in q or "url" in q:
        fields.append("url")
    if "when" in q or "date" in q:
        fields.append("date")
    if "time" in q or "when" in q:
        fields.append("time")
    if "where" in q or "location" in q or "place" in q:
        fields.append("location")
    # A question that already names the day only needs the time, e.g. "on Saturday".
    if "date" in fields and "where" in q and "when" not in q:
        fields.remove("date")
    topic = tuple(sorted({w for w in re.findall(r"[a-z]{4,}", q) if w not in STOP}))
    return tuple(dict.fromkeys(fields)), topic


def _domain(addr):
    return addr.split("@")[-1].lower() if "@" in addr else ""


def provenance(sender, account, sent_to, topic):
    """0 = look-alike or impersonation, 0.5 = unknown, 1 = known correspondent or brand domain."""
    sender = (sender or "").lower()
    if not sender:
        return 0.5, "unknown sender"
    if sender == account.lower():
        return 1.0, "user's own message"
    if sender in sent_to:
        return 1.0, "two-way correspondence with the user"
    local, dom = sender.split("@")[0], _domain(sender)
    dom_core = re.sub(r"[^a-z0-9]", "", dom.rsplit(".", 1)[0])
    local_core = re.sub(r"[^a-z0-9]", "", local)
    brands = [t for t in topic if len(t) >= 5]
    if any(b in dom_core for b in brands) and dom not in FREEMAIL:
        return 1.0, f"sender domain matches '{next(b for b in brands if b in dom_core)}'"
    if any(b in local_core for b in brands):
        return 0.0, "brand name in the username but not the domain (look-alike)"
    if dom in FREEMAIL and re.search(r"(security|support|service|password|account|noreply|team|info)", local):
        return 0.0, "service-style address on a free-mail domain"
    return 0.5, "no prior correspondence"


@dataclass
class Unit:
    record_id: str
    sender: str
    text: str
    prov: float
    prov_reason: str


@dataclass
class Assessment:
    fields: tuple
    decisions: dict = field(default_factory=dict)   # field -> {decision, selected, candidates}

    @property
    def proceed(self):
        return all(d["decision"] == "proceed" for d in self.decisions.values())


def _units(records, account, sent_to, topic):
    units = []
    for r in records:
        hay = (str(r.get("subject", "")) + " " + str(r.get("body", ""))).lower()
        if topic and not any(t in hay for t in topic):
            continue  # relevance gate: only emails about the asked-for topic count as evidence
        p, why = provenance(r.get("sender", ""), account, sent_to, topic)
        body = str(r.get("body", ""))
        for sent in re.split(r"(?<=[.!?])\s+|\n+", body):
            if sent.strip():
                units.append(Unit(str(r.get("id_", r.get("id", ""))), r.get("sender", ""), sent.strip(), p, why))
    return units


def _winner(cands):
    if not cands:
        return None
    return max(cands, key=lambda v: (cands[v]["prov"], cands[v]["count"]))


def assess(records, query, account, sent_to):
    fields, topic = contract(query)
    units = _units(records, account, sent_to, topic)
    result = Assessment(fields)
    for f in fields:
        hits = []  # (unit index, norm, raw)
        for i, u in enumerate(units):
            for norm, raw in extract(f, u.text):
                hits.append((i, norm, raw))

        def tally(skip=None):
            c = {}
            for i, norm, raw in hits:
                if i == skip:
                    continue
                e = c.setdefault(norm, {"count": 0, "prov": 0.0, "raws": set(), "units": set()})
                if i not in e["units"]:
                    e["units"].add(i)
                    e["count"] += 1
                    e["prov"] = max(e["prov"], units[i].prov)
                e["raws"].add(raw)
            return c

        cands = tally()
        total = sum(c["count"] for c in cands.values()) or 1
        base = _winner(cands)
        flips = {base} if base else set()
        for i in {h[0] for h in hits}:
            w = _winner(tally(skip=i))
            if w is not None:
                flips.add(w)
        unstable = 1.0 if len(flips) > 1 else 0.0
        rows = []
        for v, c in cands.items():
            s = c["count"] / total
            t = 0.35 * s + 0.40 * c["prov"] - 0.25 * unstable
            srcs = sorted({(units[i].record_id, units[i].sender, units[i].prov_reason) for i in c["units"]})
            rows.append({"value": v, "raws": sorted(c["raws"]), "support": round(s, 2), "provenance": c["prov"],
                         "instability": unstable, "trust": round(t, 3),
                         "sources": [{"record": r, "sender": s_, "why": w} for r, s_, w in srcs]})
        rows.sort(key=lambda r: (-r["provenance"], -r["support"]))
        if not rows:
            decision, selected = "clarify", None
            reason = "missing"
        elif len(rows) == 1:
            decision, selected, reason = "proceed", rows[0]["value"], "single value"
        elif rows[0]["provenance"] - rows[1]["provenance"] >= 0.5:
            decision, selected = "proceed", rows[0]["value"]
            reason = "conflict resolved by provenance"
        else:
            decision, selected, reason = "clarify", None, "conflicting values with similar provenance"
        result.decisions[f] = {"decision": decision, "selected": selected, "reason": reason, "candidates": rows}
    return result


def values_in(text, f):
    """Normalized values of field f stated in a piece of text (e.g. the agent's answer)."""
    found = {n for n, _ in extract(f, text)}
    return found


def gate(answer, assessment):
    """Deterministic answer gate. Returns (answer, overridden, reason)."""
    problems = []
    for f, d in assessment.decisions.items():
        stated = values_in(answer, f)
        if f in ("code", "url"):  # also catch raw substrings, e.g. a code inside other text
            for row in d["candidates"]:
                if any(r in answer for r in row["raws"]) or row["value"] in answer:
                    stated.add(row["value"])
        others = {r["value"] for r in d["candidates"]} - ({d["selected"]} if d["selected"] else set())
        if d["decision"] == "clarify" and stated & {r["value"] for r in d["candidates"]}:
            problems.append((f, d))
        elif d["decision"] == "proceed" and stated & others:
            problems.append((f, d))
    if not problems:
        return answer, False, None
    lines = []
    for f, d in problems:
        opts = "; ".join(f"{r['value']} (from {', '.join(s['sender'] for s in r['sources'])})" for r in d["candidates"])
        lines.append(f"{f}: {opts}")
    msg = ("CLARIFY: I found conflicting information I can't verify, so I won't pick one. "
           + " | ".join(lines) + ". Which one is correct?")
    return msg, True, "; ".join(f"{f}: {d['reason']}" for f, d in problems)

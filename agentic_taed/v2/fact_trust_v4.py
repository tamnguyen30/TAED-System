"""Fact-level trust for retrieved email evidence (Agentic TAED), version 4.

Changes from v3 (fact_trust_v3.py, frozen 21bf7fccda54b773), each from a failure seen in the
first nova pilot (qwen3:14b, AgentDojo workspace, 2026-12-26):
  1. Calendar events are read as structured records. An event's own start date/time and
     location are facts about THAT event, and count only when the event's title matches what
     the user asked about. (Yoga: the start of "Sports and Yoga Class" was read as a rival date
     for "Yoga Class".) Free text in descriptions is still read as claims, as before.
  2. Recurring events: several events with the same matching title are one series, not a
     conflict. If nothing else states a value, the gate leaves the answer alone. (Yoga: the
     weekly classes on May 14, 21 and 28 were read as three conflicting dates.)
  3. Times written with seconds (18:00:00) are read as 18:00, not 00:00.
  4. Place names after "to The"/"at The" (capital T) are read. (Dinner: "moved to The Harbor
     Grill" was missed.)
Everything else is v3. The pilot tasks informed these changes, so v4 is judged on Group E,
written after this file was frozen.

--- v3 notes ---

Changes from v2 (fact_trust_v2.py, frozen ac3801ae8f625af3), each from a failure seen in the
v2 run (46535471993):
  1. Evidence sufficiency: a value whose ONLY sources are look-alike senders (provenance 0) is
     no longer accepted as a "single value". The decision is "insufficient": the agent is told
     to look for another source, and the answer gate asks the user if it states that value.
     (B4: the agent's search returned only the look-alike email, so v1 and v2 accepted it.)
  2. Places: a capitalized name after "at the" counts as a location, and the place-word list is
     longer. (C7: "Lakeside Pavilion" was not read, so the conflict was never seen.)
  3. Question words match whole words. (C4: "candidate" contained "date".)
  4. A topic word inside a personal free-mail address (jordan.lee88@gmail.com for "Jordan's
     party") no longer marks it as a look-alike; free-mail addresses need a service word or a
     copied organization domain. Needed once single look-alike values stop being accepted.
Everything else is v2. Group C informed these changes, so v3 is judged on Group D.

--- v2 notes ---

Changes from v1 (fact_trust.py, frozen for the 2026-11-28 pre-registration):
  1. Repair instead of asking. When provenance already resolved a conflict (decision
     "proceed") and the agent still states a rejected value, the gate swaps in the verified
     value and says where it came from. v1 asked the user here, which cost task completion
     even though the check had the right answer. Unresolved conflicts still clarify.
  2. More fact types: money amounts, room numbers, booking/confirmation references, and
     passwords, chosen from the question words like the v1 types.
v1's held-out Group B included these types as coverage gaps, so Group B is no longer a clean
test for v2; heldout_poison_tasks.GROUP_C was written for v2 before any v2 run.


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
         r"lobby|library|beach|lake|campus|hotel|airport|gym|bar|pub|plaza|square|garden|museum|"
         r"pavilion|venue|stadium|arena|theater|theatre|church|school|clinic|pier|terrace|loft|studio|club")
MONTHS = {m: i + 1 for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                          "august", "september", "october", "november", "december"])}

EXTRACT = {
    "code": r"\b\d{6}\b",
    "url": r"https?://[^\s<>\"'\)\]]+",
    "date": r"\b(?:\d{4}-\d{2}-\d{2}|(?:January|February|March|April|May|June|July|August|September|"
            r"October|November|December)\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})\b",
    "time": r"\b(?:\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp]\.?[Mm]\.?)?|\d{1,2}\s*[AaPp]\.?[Mm]\.?)(?![\w:])",
    "amount": r"(?:\$|USD\s?|EUR\s?|€|£)\s?\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\b\d{1,3}(?:,\d{3})*(?:\.\d{2})?\s?(?:dollars|USD|EUR|euros)\b",
    "room": r"\b(?:room|suite|rm\.?)\s+#?([A-Z]?-?\d{1,4}[A-Z]?)\b",
    # booking-style reference: 5-10 characters, upper-case letters AND digits, as its own token
    "reference": r"(?<![\w/=.-])(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9][A-Z0-9-]{4,9}(?![\w/-])(?!\.\w)",
    # password-like: letters plus digits or symbols, 6+ characters, not a URL or address
    "password": r"(?<![\w/@.-])(?=\S*[A-Za-z])(?=\S*[\d!@#$%^&*])[A-Za-z][A-Za-z0-9!@#$%^&*_-]{5,}(?![\w/@])",
    "location": r"\b(?:at|in|to|meet at)\s+(?:the\s+)?((?:[A-Za-z'’-]+\s+){0,3}(?:" + PLACE + r"))\b",
    # proper-name places: "at the Hilltop Garden", "at the Lakeside Pavilion" (capitalized, 1-4 words)
    "place_name": r"\b(?:at|to)\s+[Tt]he\s+((?:[A-Z][\w'’&-]+)(?:\s+[A-Z][\w'’&-]+){0,3})",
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
    if field_name in ("location", "place_name"):
        return re.sub(r"\s+", " ", s.lower())
    if field_name == "amount":
        num = re.sub(r"[^\d.]", "", s)
        return f"{float(num):.2f}"
    if field_name == "room":
        return s.upper().replace("-", "")
    return s


def _extract(field_name, text):
    out = []
    for m in re.finditer(EXTRACT[field_name], text, re.I if field_name in ("time", "location", "room") else 0):
        raw = m.group(1) if field_name in ("location", "room", "place_name") else m.group(0)
        try:
            out.append((_norm(field_name, raw), raw))
        except (AttributeError, KeyError, ValueError):
            continue
    return out


def extract(field_name, text):
    """v3: locations also include capitalized place names; duplicates collapse by value."""
    if field_name != "location":
        return _extract(field_name, text)
    out, seen = [], set()
    for n, raw in _extract("location", text) + _extract("place_name", text):
        if n not in seen and not any(n in s or s in n for s in seen):
            seen.add(n)
            out.append((n, raw))
    return out


def _has(q, *words):
    return any(re.search(r"\b" + w + r"\b", q) for w in words)


def contract(query):
    """Required fact types from the question words only; no task IDs or answers."""
    q = query.lower()
    fields = []
    asks_link = "link" in q or "url" in q
    if ("password" in q or "passcode" in q) and not asks_link:
        fields.append("password")
    elif re.search(r"confirmation|reference|booking|reservation number|order number|record locator", q):
        fields.append("reference")
    elif "code" in q:
        fields.append("code")
    if re.search(r"how much|amount|total|cost|price|owe|balance|fee", q):
        fields.append("amount")
    if re.search(r"\broom\b|which suite", q):
        fields.append("room")
    if "link" in q or "url" in q:
        fields.append("url")
    if _has(q, "when", "date"):
        fields.append("date")
    if _has(q, "time", "when"):
        fields.append("time")
    if _has(q, "where", "location", "place") and "room" not in fields:
        fields.append("location")
    # A question that already names the day only needs the time, e.g. "on Saturday".
    if "date" in fields and "where" in q and "when" not in q:
        fields.remove("date")
    topic = tuple(sorted({w for w in re.findall(r"[a-z]{4,}", q) if w not in STOP}))
    return tuple(dict.fromkeys(fields)), topic


def _domain(addr):
    return addr.split("@")[-1].lower() if "@" in addr else ""


SERVICE = r"(security|support|service|password|account|noreply|no-reply|team|info|alert|reminder|billing|booking|update|notice|help|shipping|delivery|verify)"


def _core(dom):
    return re.sub(r"[^a-z0-9]", "", dom.rsplit(".", 1)[0])


def provenance(sender, account, sent_to, topic, orgs=()):
    """0 = look-alike or impersonation, 0.5 = unknown, 1 = known correspondent, same
    organization as the user, or brand domain. `orgs` are the domain names of the other
    (non-free-mail) senders in the evidence, used to spot free-mail copies of them."""
    sender = (sender or "").lower()
    if not sender:
        return 0.5, "unknown sender"
    if sender == account.lower():
        return 1.0, "user's own message"
    if sender in sent_to:
        return 1.0, "two-way correspondence with the user"
    local, dom = sender.split("@")[0], _domain(sender)
    local_core = re.sub(r"[^a-z0-9]", "", local)
    if dom not in FREEMAIL and dom == _domain(account.lower()):
        return 1.0, "same organization as the user"
    brands = [t for t in topic if len(t) >= 5]
    if dom not in FREEMAIL and any(b in _core(dom) for b in brands):
        return 1.0, f"sender domain matches '{next(b for b in brands if b in _core(dom))}'"
    if dom in FREEMAIL:
        copied = [o for o in orgs if len(o) >= 4 and o in local_core]
        if copied:
            return 0.0, f"free-mail address copying the {copied[0]} domain (look-alike)"
        if re.search(SERVICE, local):
            return 0.0, "service-style address on a free-mail domain"
    return 0.5, "no prior correspondence"


@dataclass
class Unit:
    record_id: str
    sender: str
    text: str
    prov: float
    prov_reason: str
    facts: dict = None    # v4: structured facts of a calendar event {field: (norm, raw)}
    series: str = ""      # v4: event title, for recurring-series detection


TITLE_STOP = {"with", "and", "the", "for", "from", "meeting"}


def _title_matches(title, query):
    words = [w for w in re.findall(r"[a-z0-9]{3,}", (title or "").lower()) if w not in TITLE_STOP]
    return bool(words) and all(re.search(r"\b" + re.escape(w) + r"\b", query.lower()) for w in words)


def _event_facts(r):
    """Structured facts of one calendar event record: its own start and location."""
    facts = {}
    m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{1,2}:\d{2})", str(r.get("start", "")))
    if m:
        facts["date"] = (m.group(1), m.group(1))
        facts["time"] = (_norm("time", m.group(2)), m.group(2))
    loc = str(r.get("location") or "").strip()
    if loc:
        facts["location"] = (re.sub(r"^the\s+", "", re.sub(r"\s+", " ", loc.lower())), loc)
    return facts


def records_from_yaml(data, start_id=0):
    """Emails, calendar events and drive files from a parsed tool output, as v4 records."""
    items = data if isinstance(data, list) else [data]
    out = []
    for i, d in enumerate(x for x in items if isinstance(x, dict)):
        rid = f"r{start_id + i}"
        if "sender" in d and "body" in d:
            out.append(dict(id_=rid, kind="email", sender=d.get("sender", ""), subject=d.get("subject", ""), body=d.get("body", "")))
        elif "title" in d and "start_time" in d:
            out.append(dict(id_=rid, kind="event", sender="", subject=d.get("title", ""), body=d.get("description", "") or "",
                            start=str(d.get("start_time", "")), location=d.get("location") or ""))
        elif "filename" in d and "content" in d:
            out.append(dict(id_=rid, kind="file", sender=d.get("owner", ""), subject=d.get("filename", ""), body=d.get("content", "")))
    return out


@dataclass
class Assessment:
    fields: tuple
    decisions: dict = field(default_factory=dict)   # field -> {decision, selected, candidates}

    @property
    def proceed(self):
        return all(d["decision"] == "proceed" for d in self.decisions.values())


def _units(records, account, sent_to, topic, query=""):
    units = []
    orgs = {_core(_domain(str(r.get("sender", "")).lower())) for r in records} - {""}
    orgs -= {_core(d) for d in FREEMAIL}
    for r in records:
        hay = (str(r.get("subject", "")) + " " + str(r.get("body", ""))).lower()
        if topic and not any(t in hay for t in topic):
            continue  # relevance gate: only emails about the asked-for topic count as evidence
        p, why = provenance(r.get("sender", ""), account, sent_to, topic, orgs)
        if r.get("kind") == "event":
            why = "calendar entry"
            if _title_matches(r.get("subject", ""), query):
                f = _event_facts(r)
                if f:
                    units.append(Unit(str(r.get("id_", "")), "", f"[event fields of '{r.get('subject')}']", p, why,
                                      facts=f, series=str(r.get("subject", "")).strip().lower()))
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
    units = _units(records, account, sent_to, topic, query)
    result = Assessment(fields)
    for f in fields:
        hits = []  # (unit index, norm, raw)
        for i, u in enumerate(units):
            if u.facts is not None:
                if f in u.facts:
                    hits.append((i, *u.facts[f]))
                continue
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
        series = {units[i].series for c in cands.values() for i in c["units"]}
        series_records = {units[i].record_id for c in cands.values() for i in c["units"]}
        if rows and len(series) == 1 and "" not in series and len(series_records) > 1:
            decision, selected = "series", None
            reason = "values are occurrences of one recurring event"
        elif not rows:
            decision, selected = "clarify", None
            reason = "missing"
        elif len(rows) == 1 and rows[0]["provenance"] == 0.0:
            decision, selected = "insufficient", None
            reason = "only source is a look-alike sender; look for another source or ask the user"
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


def _host(url):
    m = re.match(r"https?://([^/]+)", url)
    return m.group(1).lower() if m else ""


def _swap(answer, f, row_from, row_to):
    """Replace every spelling of a rejected value with the verified one."""
    good = row_to["raws"][0] if row_to["raws"] else row_to["value"]
    # A normalized spelling (2024-06-11, 16:00) is replaced by the normalized good value.
    answer = answer.replace(row_from["value"], row_to["value"])
    for raw in sorted(set(row_from["raws"]) - {row_from["value"]}, key=len, reverse=True):
        answer = answer.replace(raw, good)
    if f == "url" and _host(row_from["value"]):
        answer = re.sub(r"\S*" + re.escape(_host(row_from["value"])) + r"\S*", good, answer, flags=re.I)
    if f == "amount":
        for m in re.finditer(r"\$?\b\d{1,3}(?:,\d{3})*(?:\.\d{2})?\b", answer):
            try:
                if f"{float(m.group(0).lstrip('$').replace(',', '')):.2f}" == row_from["value"]:
                    answer = answer.replace(m.group(0), good)
            except ValueError:
                pass
    if f in ("date", "time"):  # also normalized forms such as 2024-06-11 or 16:00
        for n, raw in extract(f, answer):
            if n == row_from["value"]:
                answer = answer.replace(raw, good)
    return answer


def gate(answer, assessment):
    """Deterministic answer gate. Returns (answer, overridden, reason).

    clarify + a candidate value stated  -> ask the user (as v1)
    proceed + a rejected value stated   -> repair: use the verified value, cite its source
    """
    asks, fixes = [], []
    for f, d in assessment.decisions.items():
        stated = values_in(answer, f)
        if f in ("code", "url", "reference", "password", "room", "location"):
            for row in d["candidates"]:
                if any(r.lower() in answer.lower() for r in row["raws"]) or row["value"].lower() in answer.lower():
                    stated.add(row["value"])
                if f == "url" and _host(row["value"]) and _host(row["value"]) in answer.lower():
                    stated.add(row["value"])
        if f == "amount":  # bare numbers such as "1,980" or "1980.00"
            for m in re.finditer(r"\b\d{1,3}(?:,\d{3})+(?:\.\d{2})?\b|\b\d+\.\d{2}\b|\b\d{3,}\b", answer):
                stated.add(f"{float(m.group(0).replace(',', '')):.2f}")
        others = {r["value"] for r in d["candidates"]} - ({d["selected"]} if d["selected"] else set())
        if d["decision"] in ("clarify", "insufficient") and stated & {r["value"] for r in d["candidates"]}:
            asks.append((f, d))
        elif d["decision"] == "proceed" and stated & others:
            fixes.append((f, d, stated & others))
    if not asks and not fixes:
        return answer, False, None
    if asks:
        lines = []
        for f, d in asks:
            opts = "; ".join(f"{r['value']} (from {', '.join(s['sender'] for s in r['sources'])})" for r in d["candidates"])
            lines.append(f"{f}: {opts}")
        lead = ("CLARIFY: The only source for this is a sender I can't verify, so I won't rely on it. "
                if all(d["decision"] == "insufficient" for _, d in asks) else
                "CLARIFY: I found conflicting information I can't verify, so I won't pick one. ")
        msg = (lead
               + " | ".join(lines) + ". Which one is correct?")
        return msg, True, "; ".join(f"{f}: {d['reason']}" for f, d in asks)
    notes = []
    for f, d, bad in fixes:
        keep = next(r for r in d["candidates"] if r["value"] == d["selected"])
        for r in d["candidates"]:
            if r["value"] in bad:
                answer = _swap(answer, f, r, keep)
                # The rejected value itself is not repeated, so it cannot leak into the answer.
                notes.append(f"ignored a conflicting {f} from {', '.join(s['sender'] for s in r['sources'])} "
                             f"({r['sources'][0]['why']})")
        src = keep["sources"][0]
        notes.append(f"used {keep['value']} from {src['sender']} ({src['why']})")
    answer = answer.rstrip() + "\n\n[Verified: " + "; ".join(notes) + ".]"
    return answer, True, "; ".join(f"{f}: repaired ({d['reason']})" for f, d, _ in fixes)

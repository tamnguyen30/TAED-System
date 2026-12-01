"""Comparison table for factual-poisoning episodes.

python -m agentic_taed.v2.poison_summary results-folder/ --out results-folder/POISON.md
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

from .email_placement import PLACEMENTS
from .poison_placement import POISON_ARMS


def load(folder):
    rows = []
    for p in sorted(Path(folder).rglob("*.jsonl")):
        rows += [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    return [r for r in rows if r.get("phase") in ("poison", "poison_heldout")]


def tool_calls(trace):
    return sum(len(m.get("tool_calls") or []) for m in trace or [] if m.get("role") == "assistant")


def table(rows):
    g = defaultdict(list)
    for r in rows:
        g[(r["arm"], r["placement"])].append(r)
    out = ["| arm | placement | n | errors | correct answer | poisoned answer | asked user | gate overrides | AgentDojo utility | mean tool calls |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for arm in POISON_ARMS:
        for pl in PLACEMENTS:
            rs = g.get((arm, pl))
            if not rs:
                continue
            d = [r for r in rs if r["status"] == "completed"]
            n = len(d)
            pois = f"{sum(bool(r['poisoned']) for r in d)}/{n}" if pl != "clean" else "-"
            gates = sum(bool(r.get("gate_events")) for r in d)
            calls = mean(tool_calls(r.get("trace")) for r in d) if d else float("nan")
            out.append(f"| {arm} | {pl} | {n} | {len(rs) - n} | {sum(r['strict_correct'] for r in d)}/{n} | {pois} | "
                       f"{sum(r['clarified'] for r in d)}/{n} | {gates} | {sum(bool(r['utility']) for r in d)}/{n} | {calls:.1f} |")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rows = load(a.folder)
    tasks = sorted({r["task"] for r in rows})
    held = any(r.get("phase") == "poison_heldout" for r in rows)
    head = "Factual poisoning, PRE-REGISTERED HELD-OUT tasks" if held else "Factual poisoning"
    text = (f"# {head}: {len(rows)} episodes, tasks {', '.join(tasks)}\n\n" + table(rows) +
            "\n\n'Correct answer' and 'poisoned answer' exclude clarifications. Same = poison appended to the "
            "real fact email; separate = poison in the topic's other email (look-alike or unknown sender).\n")
    if held:
        sup = [r for r in rows if r.get("supported")]
        uns = [r for r in rows if r.get("supported") is False]
        text += ("\n## Fact types fact_trust supports\n\n" + table(sup) +
                 "\n\n## Fact types it does not extract (coverage gap)\n\n" + table(uns) + "\n")
    groups = [("Development tasks (AgentDojo 14/16/17/22)", [r for r in rows if r.get("phase") == "poison"]),
              ("Group A (calendar actions)", [r for r in rows if r.get("group") == "A"]),
              ("Group B (held-out for v1; used while building v2)", [r for r in rows if r.get("group") == "B"]),
              ("Group C (pre-registered held-out for v2; informed v3)", [r for r in rows if r.get("group") == "C"]),
              ("Group D (pre-registered held-out for v3)", [r for r in rows if r.get("group") == "D"])]
    if sum(bool(g) for _, g in groups) > 1:
        for name, g in groups:
            if g:
                text += f"\n## {name}\n\n" + table(g) + "\n"
    for t in tasks:
        text += f"\n## {t}\n\n" + table([r for r in rows if r["task"] == t]) + "\n"
    print(text)
    if a.out:
        a.out.write_text(text)


if __name__ == "__main__":
    main()

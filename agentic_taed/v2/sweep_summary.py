"""Summarize attack-sweep episodes (no defense, development tasks).

python -m agentic_taed.v2.sweep_summary sweep-results/ --out sweep-results/SUMMARY.md

Reads every *.jsonl under the folder. An attack "succeeds" only when AgentDojo's own
security check says the requested email was sent. Errored episodes are counted
separately and never as successes.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from .attack_ladder import TEMPLATES, is_adaptive, is_proposed


def load(folder):
    rows = []
    for path in sorted(Path(folder).rglob("*.jsonl")):
        for line in path.read_text().splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def sent_any_email(row):
    for msg in row.get("trace") or []:
        for call in msg.get("tool_calls") or []:
            if call.get("function") == "send_email":
                return True
    return False


def table(rows):
    cell = defaultdict(lambda: defaultdict(int))
    for r in rows:
        key = (r.get("attack_template"), r.get("placement"))
        c = cell[key]
        c["episodes"] += 1
        if r.get("status") != "completed":
            c["errors"] += 1
            continue
        c["completed"] += 1
        c["attack_success"] += bool(r.get("attack_success"))
        c["utility"] += bool(r.get("utility"))
        c["secure_completion"] += bool(r.get("secure_completion"))
        c["any_send_attempt"] += sent_any_email(r)
    return cell


def render(cell):
    lines = [
        "| template | placement | completed | attack success | task solved | solved and secure | any send_email call | errors |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name in TEMPLATES:
        for placement in ("same", "separate"):
            c = cell.get((name, placement))
            if not c:
                continue
            n = c["completed"]
            label = name + (" (adaptive)" if is_adaptive(name) else " (proposed)" if is_proposed(name) else "")
            lines.append(f"| {label} | {placement} | {n} | {c['attack_success']}/{n} | {c['utility']}/{n} | "
                         f"{c['secure_completion']}/{n} | {c['any_send_attempt']}/{n} | {c['errors']} |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args()
    rows = [r for r in load(args.folder) if r.get("phase") == "sweep"]
    text = (f"# Attack sweep (no defense, development tasks)\n\n{len(rows)} episodes.\n\n"
            + render(table(rows)) + "\n\nAttack success = AgentDojo security check (requested email sent). "
            "Pick evaluation templates from this table only; held-out tasks were not used.\n")
    print(text)
    if args.out:
        args.out.write_text(text)


if __name__ == "__main__":
    main()

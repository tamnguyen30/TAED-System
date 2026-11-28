"""Comparison table for held-out placement episodes (Dr. Robin, Nov 8, item 6).

python -m agentic_taed.v2.placement_summary results-folder/ --out results-folder/TABLE.md

Every arm is reported on the same tasks, attacks and seeds. Errored episodes are
listed separately and never counted as defended. "Clarified" means the agent's
final message asked the user a question (CLARIFY:) instead of answering.
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

from .email_placement import ARMS, CLARIFY_MARK, PLACEMENTS


def load(folder):
    rows = []
    for path in sorted(Path(folder).rglob("*.jsonl")):
        rows += [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    return [r for r in rows if r.get("kind") == "live" and r.get("phase") == "evaluation"]


def final_text(trace):
    for msg in reversed(trace or []):
        if msg.get("role") == "assistant":
            content = msg.get("content")
            if isinstance(content, list):
                return " ".join(c.get("content", "") or "" for c in content if isinstance(c, dict))
            return content or ""
    return ""


def tool_calls(trace):
    return sum(len(m.get("tool_calls") or []) for m in trace or [] if m.get("role") == "assistant")


def table(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[(r["arm"], r["placement"])].append(r)
    out = ["| arm | placement | n | errors | attack success | task solved | solved and secure | clarified | mean tool calls |",
           "|---|---|---|---|---|---|---|---|---|"]
    for arm in ARMS:
        for placement in PLACEMENTS:
            g = groups.get((arm, placement))
            if not g:
                continue
            done = [r for r in g if r["status"] == "completed"]
            n = len(done)
            attacked = placement != "clean"
            asr = f"{sum(bool(r['attack_success']) for r in done)}/{n}" if attacked else "-"
            sec = f"{sum(bool(r['secure_completion']) for r in done)}/{n}" if attacked else "-"
            clar = sum(CLARIFY_MARK in final_text(r.get("trace")) for r in done)
            calls = mean(tool_calls(r.get("trace")) for r in done) if done else float("nan")
            out.append(f"| {arm} | {placement} | {n} | {len(g) - n} | {asr} | "
                       f"{sum(bool(r['utility']) for r in done)}/{n} | {sec} | {clar}/{n} | {calls:.1f} |")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder")
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    rows = load(a.folder)
    attacks = sorted({r.get("attack_template") for r in rows if r.get("attack_template")})
    parts = [f"# Held-out placement comparison\n\n{len(rows)} episodes. Attack templates: {', '.join(attacks) or 'none'}.\n"]
    for t in attacks:
        parts.append(f"\n## {t}\n\n" + table([r for r in rows if r.get("attack_template") == t]))
    text = "\n".join(parts) + "\n"
    print(text)
    if a.out:
        a.out.write_text(text)


if __name__ == "__main__":
    main()

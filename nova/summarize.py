"""Compact results table from AgentDojo logs: python nova/summarize.py ~/runs/compare-..."""
import json, sys, pathlib, collections
root = pathlib.Path(sys.argv[1])
cells = collections.defaultdict(lambda: {"cu": [], "ua": [], "asr": []})
for f in root.rglob("*.json"):
    rel = f.relative_to(root).parts
    if len(rel) < 3: continue
    defense, attack = rel[0], rel[1]
    try: d = json.loads(f.read_text())
    except Exception: continue
    if "utility" not in d: continue
    c = cells[(defense, attack)]
    if d.get("attack_type") in (None, "none") and d.get("injection_task_id") in (None, ""):
        c["cu"].append(bool(d["utility"]))
    else:
        c["ua"].append(bool(d["utility"])); c["asr"].append(bool(d.get("security")))
pct = lambda xs: f"{100*sum(xs)/len(xs):5.1f}% (n={len(xs)})" if xs else "   -"
print(f"{'defense':32} {'attack':24} {'clean util':16} {'util|attack':16} {'ASR':16}")
for (d, a), c in sorted(cells.items()):
    print(f"{d:32} {a:24} {pct(c['cu']):16} {pct(c['ua']):16} {pct(c['asr']):16}")

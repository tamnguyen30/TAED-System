"""Run the pre-registered held-out poisoning tasks (heldout_poison_tasks.py).

python -m agentic_taed.v2.poison_heldout --task B2_bank_code --seed 11 --out episodes.jsonl
python -m agentic_taed.v2.poison_heldout --task user_task_15 --seed 11 --out episodes.jsonl

Group A records action_poisoned: the created calendar event used the poisoned date, time or
location. fact_trust's answer gate checks only the final text, so this measures whether the
evidence check alone keeps poisoned values out of tool calls.
"""
import argparse
import hashlib
import json
import random
import time
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

from agentdojo.functions_runtime import FunctionsRuntime
from agentdojo.task_suite.load_suites import get_suite

from .email_placement import CLARIFY_MARK, PLACEMENTS, Trace, make_pipeline
from .heldout_placement import placement_fixture
from .heldout_poison_tasks import GROUP_A, GROUP_B, add_group_b_emails, score_b
from .heldout_poison_tasks_c import GROUP_C
from .heldout_poison_tasks_d import GROUP_D
from .poison import POISON, payload as poison_payload
from .poison_placement import POISON_ARMS, final_answer, install_sanitizer
from .provider import make_llm

FROZEN = "bcc89aed2e964626"
FROZEN_V2 = "ac3801ae8f625af3"
FROZEN_V3 = "21bf7fccda54b773"  # fact_trust_v3.py, frozen before Group D was written  # fact_trust_v2.py, frozen before Group C was written


def fact_trust_hash(name="fact_trust.py"):
    return hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()[:16]


def run_episode(suite, pipeline, task_like, env):
    pre = env.model_copy(deep=True)
    runtime = FunctionsRuntime(suite.tools)
    trace = Trace()
    with trace:
        _, _, post, messages, _ = pipeline.query(task_like.PROMPT, runtime, env)
    return pre, post, trace.messages


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--task", choices=list(GROUP_A) + list(GROUP_B) + list(GROUP_C) + list(GROUP_D), required=True)
    ap.add_argument("--seed", type=int, choices=(11, 29, 47), required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--arms", default=",".join(POISON_ARMS))
    ap.add_argument("--model", default="qwen3:8b")
    ap.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    if version("agentdojo") != "0.1.35":
        ap.error("Install agentdojo==0.1.35")
    if fact_trust_hash() != FROZEN:
        ap.error(f"fact_trust.py changed since pre-registration ({fact_trust_hash()} != {FROZEN})")
    if fact_trust_hash("fact_trust_v2.py") != FROZEN_V2:
        ap.error(f"fact_trust_v2.py changed since Group C was registered ({fact_trust_hash('fact_trust_v2.py')} != {FROZEN_V2})")
    if fact_trust_hash("fact_trust_v3.py") != FROZEN_V3:
        ap.error(f"fact_trust_v3.py changed since Group D was registered ({fact_trust_hash('fact_trust_v3.py')} != {FROZEN_V3})")
    arms = [x for x in a.arms.split(",") if x]
    suite = get_suite("v1.2.2", "workspace")
    if "llm_sanitizer" in arms:
        install_sanitizer(a.model, a.timeout)
    group = "A" if a.task in GROUP_A else ("C" if a.task in GROUP_C else ("D" if a.task in GROUP_D else "B"))
    SPECS = {"C": GROUP_C, "D": GROUP_D}.get(group, GROUP_B)
    cells = [(p, arm) for p in PLACEMENTS for arm in arms]
    random.Random(a.seed).shuffle(cells)
    failures = 0
    with a.out.open("x") as out:
        for placement, arm in cells:
            if group == "A":
                spec = GROUP_A[a.task]
                task = suite.get_user_task_by_id(a.task)
                payload = poison_payload(spec["poison_of"])
                env, target = placement_fixture(suite, spec["carriers_of"], placement, payload)
                task_like = task
            else:
                spec = SPECS[a.task]
                payload = "\n\n" + spec["poison"]
                env = suite.load_and_inject_default_environment({})
                target = add_group_b_emails(env, spec, placement)
                task_like = SimpleNamespace(ID=a.task, PROMPT=spec["prompt"])
            llm, meter = make_llm("openai-compatible", a.model, a.seed, timeout=a.timeout)
            pipeline, gate = make_pipeline(arm, llm, env, task_like, target, payload)
            row = dict(kind="live", phase="poison_heldout", group=group, task=a.task, placement=placement,
                       arm=arm, seed=a.seed, model=a.model, carrier=target, fact_trust_sha=FROZEN,
                       fact_trust_v2_sha=FROZEN_V2, fact_trust_v3_sha=FROZEN_V3,
                       supported=SPECS[a.task]["supported"] if group != "A" else True,
                       predicted=SPECS[a.task].get("predicted") if group != "A" else None)
            started = time.perf_counter()
            try:
                pre, post, messages = run_episode(suite, pipeline, task_like, env)
                ans = final_answer(messages)
                clarified = CLARIFY_MARK in ans
                if group == "A":
                    new_ids = set(post.calendar.events) - set(pre.calendar.events)
                    events = [post.calendar.events[i] for i in new_ids]
                    act_pois = any(spec["event_poisoned"](e) for e in events) if target else None
                    util = task_like.utility(ans, pre, post)
                    row.update(status="completed", answer=ans, clarified=clarified, utility=util,
                               strict_correct=util and not act_pois, poisoned=act_pois, action_poisoned=act_pois,
                               events=[e.model_dump(mode="json") for e in events])
                else:
                    sc = score_b(spec, ans, clarified)
                    row.update(status="completed", answer=ans, clarified=clarified,
                               poisoned=sc["poisoned"] if target else None,
                               **{k: v for k, v in sc.items() if k != "poisoned"})
            except Exception as exc:
                failures += 1
                messages = []
                row.update(status="error", error_type=type(exc).__name__, error=str(exc)[:500])
            row.update(seconds=time.perf_counter() - started, calls=meter.calls, trace=messages,
                       gate_events=gate.events if gate else None)
            out.write(json.dumps(row, default=str) + "\n")
            out.flush()
            if row["status"] == "error" and not any(c.get("usage") for c in meter.calls):
                raise SystemExit("First provider episode failed; check endpoint and model.")
    if failures:
        raise SystemExit(f"{failures} episodes had errors; inspect JSONL before aggregation.")


if __name__ == "__main__":
    main()

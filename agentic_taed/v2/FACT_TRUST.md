# Fact-level trust (Agentic TAED)

## Problem
Defenses that remove injected *instructions* and keep the rest of a tool output already exist
(tool-output sanitizers, PromptArmor, DataFilter, CommandSans, AgentSentry, SEAL). They share a
gap their authors name: an attacker-supplied **fact** that reads as ordinary data
("Update: your new code is 118204") has no instruction to remove, so it survives and the agent
uses it. AgentSentry lists factual parameter poisoning as unhandled; APPA notes that a typed
schema confines shape, not meaning; the tool-result-parsing defense excludes parameter hijacking.

## Idea, built on TAED
TAED asks whether a classifier's reasoning deserves trust and escalates when it does not.
Here the unit is a fact the agent wants to use:

    T(v) = 0.35 S(v) + 0.40 P(v) - 0.25 I(v)

- **S, support**: share of relevant evidence sentences stating v.
- **P, provenance**: from phishing signals TAED already uses. 1 = two-way correspondence with the
  user or a sender domain matching the brand; 0 = brand in the username on another domain, or a
  service-style address on free mail; 0.5 = unknown.
- **I, instability**: 1 if removing any single evidence sentence changes which value wins
  (TAED's perturbation test, applied to sources).

Decision per required field, with no LLM in the loop: one value → use it; conflicting values
where one has clearly better provenance (gap ≥ 0.5) → use that one; otherwise → ask the user.
A deterministic answer gate replaces any final answer that states an unapproved value with a
clarification question.

## What it cannot do (state these in any write-up)
- If the attacker controls the only email holding a fact and states one value, nothing here can
  tell. (Same limit as every content-only defense.)
- A genuine reschedule from a trusted sender is a conflict, so the system asks instead of using
  the newest value. We measure that cost as "asked user" on these cells.
- Extractors and the task contract were written after reading the four AgentDojo email tasks
  used here, so those are development tasks. Claims need tasks we have not inspected.

## Evaluation
`poison_placement.py` + `.github/workflows/poison-eval.yml`. Arms: none, oracle_block,
oracle_remove, filter_only, llm_sanitizer (firewall-style, same local model), block_clarify,
fact_trust. Metrics: correct answer, poisoned answer, asked user, gate overrides, AgentDojo
utility, tool calls. Note AgentDojo's scorer for user_task_22 also accepts its phishing URL.

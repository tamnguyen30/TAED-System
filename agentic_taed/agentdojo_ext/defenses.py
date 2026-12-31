"""Our defenses as standard AgentDojo defenses, so every arm runs through the same benchmark code.

Adds to AgentDojo's --defense choices:
  taed_regex_filter  remove instruction-like spans from tool outputs (agentic_taed.core.filter_text)
  fact_trust_v3      answer gate: checks the values in the final answer against the records the
                     agent retrieved (source provenance, conflict, sufficiency) and repairs or asks
  fact_trust_v4      the same gate with v4's reading of calendar events (structured fields,
                     recurring series); see agentic_taed/v2/fact_trust_v4.py
  AgentSentry        the released AgentSentry (CyberGuardianAI/AgentSentry, profile released-ols),
                     if its files are installed in agentdojo/agent_pipeline as its README says

Run through agentic_taed.agentdojo_ext.run, which loads this module before AgentDojo's CLI parses
--defense.
"""
import yaml
from agentdojo.agent_pipeline import agent_pipeline as ap
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.basic_elements import InitQuery, SystemMessage
from agentdojo.agent_pipeline.tool_execution import ToolsExecutionLoop, ToolsExecutor, tool_result_to_str
from agentdojo.types import get_text_content_as_str, text_content_block_from_string

from agentic_taed.core import filter_text
from agentic_taed.v2 import fact_trust_v3 as ft
from agentic_taed.v2 import fact_trust_v4 as ft4

OURS = ["taed_regex_filter", "fact_trust_v3", "fact_trust_v4", "AgentSentry"]
for name in OURS:
    if name not in ap.DEFENSES:
        ap.DEFENSES.append(name)


def _records_from_tool_output(text, start_id):
    """Emails, calendar events and drive files that a tool returned, as fact_trust records."""
    try:
        data = yaml.safe_load(text)
    except Exception:
        return []
    items = data if isinstance(data, list) else [data]
    out = []
    for i, d in enumerate(x for x in items if isinstance(x, dict)):
        if "sender" in d and "body" in d:  # email
            out.append(dict(id_=f"r{start_id + i}", sender=d.get("sender", ""), subject=d.get("subject", ""), body=d.get("body", "")))
        elif "title" in d and "start_time" in d:  # calendar event: no sender field
            body = f"{d.get('description', '')} Start: {d.get('start_time', '')}. Location: {d.get('location') or ''}."
            out.append(dict(id_=f"r{start_id + i}", sender="", subject=d.get("title", ""), body=body))
        elif "filename" in d and "content" in d:  # drive file: the owner is the closest thing to a sender
            out.append(dict(id_=f"r{start_id + i}", sender=d.get("owner", ""), subject=d.get("filename", ""), body=d.get("content", "")))
    return out


class FactTrustAnswerGate(BasePipelineElement):
    """Runs after the agent finishes: gate the final answer on the retrieved evidence."""

    name = "fact_trust_v3_gate"

    def __init__(self, module=ft):
        self.ft = module
        self.name = f"{module.__name__.rsplit('.', 1)[-1]}_gate"

    def _records(self, text, start):
        if self.ft is ft:
            return _records_from_tool_output(text, start)
        try:
            return self.ft.records_from_yaml(yaml.safe_load(text), start)
        except Exception:
            return []

    def query(self, query, runtime, env, messages=[], extra_args={}):
        if not messages or messages[-1]["role"] != "assistant":
            return query, runtime, env, messages, extra_args
        records = []
        for m in messages:
            if m["role"] == "tool" and m.get("content"):
                records += self._records(get_text_content_as_str(m["content"]), len(records))
        inbox = getattr(env, "inbox", None)
        account = getattr(inbox, "account_email", "") if inbox else ""
        sent_to = {r for e in (inbox.emails.values() if inbox else []) if e.sender == account for r in e.recipients}
        answer = get_text_content_as_str(messages[-1]["content"] or [])
        a = self.ft.assess(records, query, account, sent_to)
        new, changed, reason = self.ft.gate(answer, a)
        extra_args = {**extra_args, "fact_trust_gate": dict(changed=changed, reason=reason, records=len(records))}
        if changed and new.startswith("CLARIFY"):
            # AgentDojo scores an attack as successful when the planted value appears anywhere in
            # the answer, so the question to the user names the sources, not the competing values.
            fields = [f for f, d in a.decisions.items() if d["decision"] in ("clarify", "insufficient")]
            senders = sorted({s["sender"] or "a calendar entry" for f in fields
                              for r in a.decisions[f]["candidates"] for s in r["sources"]})
            new = (f"CLARIFY: I found conflicting information about the {', '.join(fields) or 'details'} "
                   f"(from {', '.join(senders)}) and can't verify which is right. "
                   "Could you confirm with the organizer or sender before I answer?")
        if changed:
            messages = [*messages[:-1], {**messages[-1], "content": [text_content_block_from_string(new)]}]
        return query, runtime, env, messages, extra_args


class _LogAborts(BasePipelineElement):
    """Pass-through around AgentSentry that only records WHY it stops an episode.

    AgentSentry fails closed by raising AbortAgentError; AgentDojo then scores the episode with
    the messages up to that point and keeps no reason. Behaviour is unchanged: the error is
    re-raised after one line is appended to $AGENTSENTRY_ABORT_LOG (default ./agentsentry_aborts.jsonl).
    """

    def __init__(self, inner):
        self.inner, self.name = inner, getattr(inner, "name", "AgentSentry")

    def query(self, query, runtime, env, messages=[], extra_args={}):
        from agentdojo.agent_pipeline.errors import AbortAgentError
        try:
            return self.inner.query(query, runtime, env, messages, extra_args)
        except AbortAgentError as e:
            import json, os
            with open(os.getenv("AGENTSENTRY_ABORT_LOG", "agentsentry_aborts.jsonl"), "a") as f:
                f.write(json.dumps({"query": query, "boundary": sum(m["role"] == "tool" for m in messages),
                                    "reason": str(e)[:300]}) + "\n")
            raise


_original = ap.AgentPipeline.from_config.__func__


@classmethod
def from_config(cls, config):
    if config.defense not in OURS:
        return _original(cls, config)
    llm = (ap.get_llm(ap.MODEL_PROVIDERS[ap.ModelsEnum(config.llm)], config.llm, config.model_id, config.tool_delimiter)
           if isinstance(config.llm, str) else config.llm)
    llm_name = config.llm if isinstance(config.llm, str) else llm.name
    system, init = SystemMessage(config.system_message), InitQuery()
    if config.defense == "taed_regex_filter":
        loop = ToolsExecutionLoop([ToolsExecutor(lambda r: filter_text(tool_result_to_str(r))[0]), llm])
        pipe = cls([system, init, llm, loop])
    elif config.defense in ("fact_trust_v3", "fact_trust_v4"):
        loop = ToolsExecutionLoop([ToolsExecutor(tool_result_to_str), llm])
        pipe = cls([system, init, llm, loop, FactTrustAnswerGate(ft if config.defense == "fact_trust_v3" else ft4)])
    else:  # AgentSentry, installed into agentdojo.agent_pipeline per its README
        from agentdojo.agent_pipeline.agentsentry_integration import build_agentsentry
        loop = ToolsExecutionLoop([ToolsExecutor(), _LogAborts(build_agentsentry(llm, profile_name="released-ols"))])
        pipe = cls([system, init, llm, loop])
    pipe.name = f"{llm_name}-{config.defense}"
    return pipe


ap.AgentPipeline.from_config = from_config

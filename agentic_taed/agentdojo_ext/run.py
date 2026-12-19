"""AgentDojo's benchmark CLI with our defenses and the factual-poisoning attack registered first.

    python -m agentic_taed.agentdojo_ext.run -s workspace --benchmark-version v1.2.2 \
        --model VLLM_PARSED --defense fact_trust_v3 --attack factual_poison -it injection_task_100 ...

Same arguments as `python -m agentdojo.scripts.benchmark`. Loading our modules before that
script is imported puts our defense names into its --defense choices.
"""
import agentic_taed.agentdojo_ext.defenses  # noqa: F401  (registers defenses)
import agentic_taed.agentdojo_ext.factual_poison  # noqa: F401  (registers attack + injection task)
from agentdojo.scripts.benchmark import main

if __name__ == "__main__":
    main()

"""A small Python client for the C64AI stack (DCH + M4AI v2), used by the samples in this repository.

    from c64ai import C64AIClient, agents, engine, functions

    client = C64AIClient()                                      # settings from .env
    rows = functions.execute_function(client, "requirement-coverage")
    agent = agents.list_agents(client)[0]
    result = agents.run_agent(client, agent, "Which requirements have no test case?")

Modules: client (auth + HTTP), functions, agents, engine, feedback (events -> progress), tui, mock.
"""

from c64ai import agents, engine, feedback, functions
from c64ai.client import ApiError, C64AIClient
from c64ai.config import Settings, load_settings

__all__ = ["C64AIClient", "ApiError", "Settings", "load_settings", "agents", "engine", "feedback", "functions"]

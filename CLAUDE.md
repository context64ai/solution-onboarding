# CLAUDE.md

The instructions for coding agents in this repository are in AGENTS.md:

@AGENTS.md

Claude Code specifics:
- Ask the user to type `! python tools/discover.py > stack.md` if you need the live inventory and can't
  read `.env` yourself.
- Prefer running the samples in mock mode (`C64AI_MOCK=1 C64AI_MOCK_SPEED=0.05`) with piped input over
  live runs; run live once to verify.

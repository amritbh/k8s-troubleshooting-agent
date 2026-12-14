"""ADK root_agent export for `agents-cli` and `adk`."""

from k8s_investigator.adk_agent import create_adk_agent

root_agent = create_adk_agent()

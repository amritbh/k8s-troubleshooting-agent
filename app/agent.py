"""ADK root_agent and App export for `agents-cli`, `adk`, and FastAPI serving."""

from google.adk.apps import App

from k8s_investigator.adk_agent import create_adk_agent

root_agent = create_adk_agent()
app = App(root_agent=root_agent, name="app")

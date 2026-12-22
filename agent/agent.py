"""Configure the Google ADK payment operations agent."""

from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.models.google_llm import Gemini
from google.adk.tools import BaseTool, ToolContext

from agent.evidence import record_evidence
from agent.grounding_callbacks import (
    use_complete_model_responses,
    validate_final_answer,
)
from agent.instructions import AGENT_INSTRUCTIONS, READ_ONLY_AGENT_INSTRUCTIONS
from agent.operational_config import read_only_enabled
from agent.tools.bigquery_tool import query_ops_data
from agent.tools.incident_tool import incident_tool
from agent.tools.prediction_tool import predict_incident_risk
from agent.tools.runbook_tool import get_runbook
from ml.predict import required_env

load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


async def prepare_incident_confirmation(
    tool: BaseTool, args: dict[str, Any], tool_context: ToolContext
) -> dict | None:
    """Prepare evidence before ADK's outer gate pauses an incident proposal."""
    if tool is not incident_tool or tool_context.tool_confirmation is not None:
        return None
    proposal = await incident_tool.run_async(args=args, tool_context=tool_context)
    if proposal["status"] == "confirmation_required":
        tool_context.actions.skip_summarization = True
    return proposal


READ_ONLY = read_only_enabled()

root_agent = Agent(
    name="ops_intelligence_agent",
    model=Gemini(
        model=required_env("GEMINI_MODEL"),
        client_kwargs={
            "vertexai": True,
            **({} if READ_ONLY else {"project": required_env("GOOGLE_CLOUD_PROJECT")}),
            "location": required_env("GOOGLE_CLOUD_LOCATION"),
        },
    ),
    description="Investigates payment operations and proposes incidents for explicit operator approval.",
    instruction=READ_ONLY_AGENT_INSTRUCTIONS if READ_ONLY else AGENT_INSTRUCTIONS,
    tools=[query_ops_data, predict_incident_risk, get_runbook]
    + ([] if READ_ONLY else [incident_tool]),
    before_model_callback=use_complete_model_responses,
    after_model_callback=validate_final_answer,
    before_tool_callback=None if READ_ONLY else prepare_incident_confirmation,
    after_tool_callback=record_evidence,
)

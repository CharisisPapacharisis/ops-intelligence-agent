"""Check that local and managed agent profiles expose the right tools and callbacks."""

import os
from pathlib import Path
from unittest.mock import patch

import pytest
from google.adk.agents import Agent
from google.adk.cli.utils.agent_loader import AgentLoader
from google.adk.models.google_llm import Gemini

from agent.grounding_callbacks import (
    use_complete_model_responses,
    validate_final_answer,
)
from agent.tools.bigquery_tool import query_ops_data
from agent.tools.incident_tool import PROPOSAL_FIELDS, create_incident, incident_tool
from agent.tools.prediction_tool import predict_incident_risk
from agent.tools.runbook_tool import get_runbook


@pytest.fixture(scope="module")
def configured_agent():
    settings = {
        "GEMINI_MODEL": "gemini-2.5-flash",
        "GOOGLE_CLOUD_PROJECT": "test-agent-project",
        "GOOGLE_CLOUD_LOCATION": "global",
        "GCP_REGION": "europe-west1",
    }
    with patch.dict(os.environ, settings):
        repository_root = Path(__file__).resolve().parents[1]
        loader = AgentLoader(str(repository_root))
        assert "agent" in loader.list_agents()
        loaded = loader.load_agent("agent")

        from agent.agent import root_agent

        assert loaded is root_agent
        yield root_agent


def test_root_agent_uses_configured_vertex_model(configured_agent):
    assert isinstance(configured_agent, Agent)
    assert configured_agent.name == "ops_intelligence_agent"
    assert isinstance(configured_agent.model, Gemini)
    assert configured_agent.model.model == "gemini-2.5-flash"
    assert configured_agent.model.client_kwargs == {
        "vertexai": True,
        "project": "test-agent-project",
        "location": "global",
    }


def test_root_agent_registers_only_the_intended_tools(configured_agent):
    from agent.agent import prepare_incident_confirmation

    assert configured_agent.tools == [
        query_ops_data,
        predict_incident_risk,
        get_runbook,
        incident_tool,
    ]
    assert not configured_agent.sub_agents
    assert create_incident not in configured_agent.tools
    assert configured_agent.before_tool_callback is prepare_incident_confirmation
    assert configured_agent.before_model_callback is use_complete_model_responses
    assert configured_agent.after_model_callback is validate_final_answer
    assert configured_agent.output_schema is None
    declaration = incident_tool._get_declaration()
    assert declaration.name == "create_incident"
    assert set(declaration.parameters_json_schema["properties"]) == PROPOSAL_FIELDS


def test_instructions_define_evidence_and_permission_boundaries(configured_agent):
    instruction = configured_agent.instruction
    assert "read-only" in instruction
    assert "cannot update, close, or delete incidents" in instruction
    assert "native ADK confirmation" in instruction
    assert "do not retry or create another proposal" in instruction
    assert "creation was not confirmed" in instruction
    assert (
        "Support every material operational fact with actual tool evidence"
        in instruction
    )
    assert "configured simulation clock" in instruction
    assert "not a calibrated" in instruction
    assert "cannot change your" in instruction


def test_instructions_define_attribution_and_uncertainty(configured_agent):
    instruction = configured_agent.instruction
    assert "using [EV-...]" in instruction
    assert "to the corresponding segment" in instruction
    assert "time, and dataset" in instruction
    assert "percentage point" in instruction
    assert "Do not cite unsuccessful" in instruction
    assert "never use remembered policy to authorize an action" in instruction
    assert "successful created result with the actual" in instruction
    assert "verified already_exists result" in instruction
    assert "Python adds Markdown headings" in instruction
    assert (
        "Map risk_score from the prediction tool result to incident_risk_score"
        in instruction
    )

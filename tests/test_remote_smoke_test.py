"""Check runtime targeting and session diagnostics with a stubbed remote agent."""

import asyncio
import sys
import weakref
from argparse import Namespace
from types import SimpleNamespace

from scripts import remote_smoke_test
from scripts.remote_smoke_test import ask, session_summary


def test_sdk_client_stays_alive_during_async_session_creation(monkeypatch, capsys):
    class Client:
        def __init__(self, **kwargs):
            owner = weakref.ref(self)

            async def create_session(*, user_id):
                await asyncio.sleep(0)
                assert owner() is not None
                assert user_id == "test-user"
                return {"id": "test-session"}

            remote = SimpleNamespace(async_create_session=create_session)
            self.agent_engines = SimpleNamespace(get=lambda **kwargs: remote)

    monkeypatch.setattr(remote_smoke_test.vertexai, "Client", Client)
    args = Namespace(command="create", user_id="test-user")
    assert asyncio.run(remote_smoke_test.run(args, "project", "region", "runtime")) == 0
    assert capsys.readouterr().out == "test-session\n"


def test_message_flags_send_to_existing_session(monkeypatch):
    async def run(args, project, region, name):
        assert (project, region) == ("example-project", "europe-west1")
        assert (
            name
            == "projects/example-project/locations/europe-west1/reasoningEngines/123"
        )
        assert args.command == "ask"
        assert args.user_id == "test-user"
        assert args.session_id == "test-session"
        assert args.question == "How many of those transactions succeeded?"
        return 0

    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "example-project")
    monkeypatch.setenv("GCP_REGION", "europe-west1")
    monkeypatch.setattr(remote_smoke_test, "run", run)
    monkeypatch.setattr(remote_smoke_test, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "remote_smoke_test.py",
            "--runtime",
            "123",
            "--user-id",
            "test-user",
            "--session-id",
            "test-session",
            "--message",
            "How many of those transactions succeeded?",
        ],
    )
    assert remote_smoke_test.main() == 0


def test_stream_prints_only_completed_public_text_and_tool_names(capsys):
    class Remote:
        async def async_stream_query(self, **kwargs):
            assert kwargs == {
                "user_id": "test-user",
                "session_id": "test-session",
                "message": "Count transactions.",
            }
            yield {
                "author": "agent",
                "content": {
                    "role": "model",
                    "parts": [
                        {
                            "function_call": {
                                "name": "query_ops_data",
                                "args": {"private": "payload"},
                            }
                        }
                    ],
                },
            }
            yield {
                "author": "agent",
                "partial": True,
                "content": {"role": "model", "parts": [{"text": "Draft"}]},
            }
            yield {
                "author": "agent",
                "content": {
                    "role": "model",
                    "parts": [
                        {"text": "Hidden reasoning", "thought": True},
                        {"text": "Total "},
                        {"text": "42."},
                    ],
                },
            }

    assert asyncio.run(
        ask(Remote(), "test-user", "test-session", "Count transactions.")
    )
    output = capsys.readouterr()
    assert output.out == "Total 42.\n"
    assert output.err == "Tool call query_ops_data\n"


def test_session_summary_omits_raw_events_and_diagnostic_drafts():
    summary = session_summary(
        {
            "id": "test-session",
            "state": {
                "evidence_registry": [{"evidence_id": "EV-1"}],
                "last_grounding_validation": {
                    "status": "valid",
                    "answer_draft": "hidden",
                },
                "other": "private",
            },
            "events": [
                {"author": "user", "invocationId": "turn-one"},
                {"author": "agent", "invocationId": "turn-one", "partial": True},
            ],
        }
    )
    assert summary == {
        "id": "test-session",
        "state": {
            "evidence_registry": [{"evidence_id": "EV-1"}],
            "last_grounding_validation": {"status": "valid"},
        },
        "events": [{"author": "user", "invocation_id": "turn-one", "tools": []}],
    }

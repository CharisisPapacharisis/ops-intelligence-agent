"""Exercise the deployed ADK agent and inspect managed sessions."""

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import vertexai
from dotenv import load_dotenv
from google.adk.events import Event
from google.auth.exceptions import DefaultCredentialsError
from google.genai.errors import APIError

STATE_KEYS = (
    "evidence_registry",
    "last_operational_observation",
    "last_grounding_validation",
)
DIAGNOSTIC_KEYS = (
    "invocation_id",
    "status",
    "checked_count",
    "valid_count",
    "invalid_count",
    "error_codes",
    "fallback_used",
)


def runtime_resource(value: str) -> tuple[str, str, str]:
    """Resolve the deployed runtime ID or an explicit resource name."""
    if re.fullmatch(r"[0-9]+", value):
        project = os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
        region = os.getenv("GCP_REGION", "").strip()
        if not project or not region:
            raise ValueError(
                "Set GOOGLE_CLOUD_PROJECT and GCP_REGION for a numeric runtime ID."
            )
        value = f"projects/{project}/locations/{region}/reasoningEngines/{value}"
    match = re.fullmatch(
        r"projects/([\w-]+)/locations/([\w-]+)/reasoningEngines/[0-9]+", value
    )
    if not match:
        raise ValueError(
            "Provide --runtime or set AGENT_ENGINE_ID to a runtime ID or resource name."
        )
    return *match.groups(), value


def response_dict(value: Any) -> dict:
    """Accept the SDK's decoded output or a model returned directly."""
    return value if isinstance(value, dict) else value.model_dump(mode="json")


def tool_summary(event: Event) -> list[str]:
    return [
        *(f"call {call.name}" for call in event.get_function_calls()),
        *(f"result {result.name}" for result in event.get_function_responses()),
    ]


async def ask(remote: Any, user_id: str, session_id: str, question: str) -> bool:
    answer = ""
    async for chunk in remote.async_stream_query(
        user_id=user_id, session_id=session_id, message=question
    ):
        event = Event.model_validate(chunk)
        if event.error_code:
            print("The agent reported an execution error.", file=sys.stderr)
            return False
        if event.partial:
            continue
        for operation in tool_summary(event):
            print(f"Tool {operation}", file=sys.stderr)
        # ADK emits an aggregated event after partial chunks. Our grounding
        # callback validates completed responses, so never print partial text.
        if (
            event.is_final_response()
            and event.author != "user"
            and event.content
            and event.content.role in (None, "model")
        ):
            text = "".join(
                part.text or ""
                for part in event.content.parts or []
                if not part.thought
            )
            if text.strip():
                answer = text
    if not answer:
        print("The agent returned no completed answer.", file=sys.stderr)
        return False
    print(answer)
    return True


def session_summary(session: dict) -> dict:
    state = session.get("state") or {}
    visible_state = {key: state[key] for key in STATE_KEYS if key in state}
    if isinstance(diagnostic := visible_state.get("last_grounding_validation"), dict):
        # Evaluation diagnostics can contain draft text. Show only validation metadata.
        visible_state["last_grounding_validation"] = {
            key: diagnostic[key] for key in DIAGNOSTIC_KEYS if key in diagnostic
        }
    events = map(Event.model_validate, session.get("events") or [])
    return {
        "id": session["id"],
        "state": visible_state,
        "events": [
            {
                "author": event.author,
                "invocation_id": event.invocation_id,
                "tools": tool_summary(event),
            }
            for event in events
            if not event.partial
        ],
    }


async def run(args: argparse.Namespace, project: str, region: str, name: str) -> int:
    step = "Runtime lookup"
    try:
        # Let the SDK load ADC with the Cloud Platform scope and refresh it.
        # The SDK's async client closes the shared transport when collected.
        # Keep its owning Client alive while invoking the remote agent.
        client = vertexai.Client(project=project, location=region)
        remote = client.agent_engines.get(name=name)
        step = f"Remote {args.command}"
        if args.command == "create":
            create_session = getattr(remote, "async_create_session", None)
            if not callable(create_session):
                print(
                    "The runtime does not expose async_create_session.", file=sys.stderr
                )
                return 1
            session = response_dict(await create_session(user_id=args.user_id))
            print(session["id"])
        elif args.command == "ask":
            return (
                0
                if await ask(remote, args.user_id, args.session_id, args.question)
                else 1
            )
        elif args.command == "inspect":
            session = response_dict(
                await remote.async_get_session(
                    user_id=args.user_id, session_id=args.session_id
                )
            )
            print(json.dumps(session_summary(session), indent=2))
        else:
            result = response_dict(
                await remote.async_list_sessions(user_id=args.user_id)
            )
            for session in result.get("sessions") or []:
                print(response_dict(session)["id"])
    except DefaultCredentialsError:
        print("Application Default Credentials are unavailable.", file=sys.stderr)
        return 1
    except APIError as exc:
        print(f"{step} failed (HTTP {exc.code}).", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - SDK errors can include raw remote response bodies.
        print(f"{step} failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--runtime", help="Runtime resource name or ID. Defaults to AGENT_ENGINE_ID."
    )
    parser.add_argument(
        "--user-id", required=True, help="Reuse this test user ID across turns."
    )
    parser.add_argument(
        "--session-id",
        dest="query_session_id",
        help="Managed session to send a message to.",
    )
    parser.add_argument(
        "--message", help="Send this question to the specified session."
    )
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("create", help="Create a managed session and print its ID.")
    question = commands.add_parser(
        "ask", help="Send a question to an existing session."
    )
    question.add_argument("session_id")
    question.add_argument("question")
    commands.add_parser(
        "inspect", help="Show selected state and event summaries."
    ).add_argument("session_id")
    commands.add_parser("list", help="List managed session IDs for this user.")
    args = parser.parse_args()
    if args.command is None:
        if (
            not (args.query_session_id or "").strip()
            or not (args.message or "").strip()
        ):
            parser.error(
                "Provide both --session-id and --message, or choose a subcommand."
            )
        args.command = "ask"
        args.session_id = args.query_session_id
        args.question = args.message
    elif args.query_session_id is not None or args.message is not None:
        parser.error("--session-id and --message are used without a subcommand.")

    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    try:
        target = runtime_resource(
            (args.runtime or os.getenv("AGENT_ENGINE_ID", "")).strip()
        )
    except ValueError as exc:
        parser.error(str(exc))
    return asyncio.run(run(args, *target))


if __name__ == "__main__":
    raise SystemExit(main())

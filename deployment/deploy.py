"""Validate, create, or update the read-only Ops Intelligence Agent Runtime."""

import argparse
import os
import re
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

import cloudpickle
import vertexai
from dotenv import load_dotenv
from vertexai import agent_engines, types

from agent.tools.runbook_tool import RUNBOOKS, SNAPSHOT_DIRECTORY, SNAPSHOT_FALLBACK_ENV
from ml.predict import validate_prediction_target

ROOT = Path(__file__).resolve().parents[1]
DISPLAY_NAME = "ops-intelligence-agent-v2"
STAGING_PREFIX = f"agent-runtime/{DISPLAY_NAME}"
REQUIREMENTS = "deployment/requirements.txt"
TELEMETRY_ENV = "GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY"
RUNBOOK_SNAPSHOT_FILES = tuple(
    (SNAPSHOT_DIRECTORY / filename).as_posix() for filename, _ in RUNBOOKS.values()
)

RUNTIME_FILES = (
    "agent/__init__.py",
    "agent/agent.py",
    "agent/evidence.py",
    "agent/grounding.py",
    "agent/grounding_callbacks.py",
    "agent/instructions.py",
    "agent/operational_config.py",
    "agent/tools/__init__.py",
    "agent/tools/bigquery_tool.py",
    "agent/tools/incident_tool.py",
    "agent/tools/prediction_tool.py",
    "agent/tools/runbook_tool.py",
    "data/__init__.py",
    "data/deploy_views.py",
    "data/prepare_ml_data.py",
    "ml/__init__.py",
    "ml/predict.py",
)

REQUIRED_ENV = (
    "GOOGLE_CLOUD_LOCATION",
    "GEMINI_MODEL",
    "GCP_REGION",
    "BQ_MAX_BYTES_BILLED",
    "VERTEX_ENDPOINT_ID",
    "VERTEX_MODEL_ID",
    "VERTEX_MODEL_VERSION",
    "FIRESTORE_DATABASE",
    "FIRESTORE_COLLECTION",
)


def deployment_location(env: Mapping[str, str]) -> tuple[str, str]:
    project = env.get("GOOGLE_CLOUD_PROJECT", "").strip()
    region = env.get("GCP_REGION", "").strip()
    if not project or not region:
        raise ValueError("Set GOOGLE_CLOUD_PROJECT and GCP_REGION for deployment.")
    return project, region


def deployment_config(env: Mapping[str, str]) -> types.AgentEngineConfig:
    """Validate local inputs and construct the installed SDK's create schema."""
    project, region = deployment_location(env)
    bucket = f"{project}-ops-artifacts"
    values = {key: env.get(key, "").strip() for key in REQUIRED_ENV}
    missing = [key for key, value in values.items() if not value]
    if missing:
        raise ValueError(f"Missing deployment settings: {', '.join(missing)}")
    if (
        not values["BQ_MAX_BYTES_BILLED"].isdecimal()
        or int(values["BQ_MAX_BYTES_BILLED"]) < 1
    ):
        raise ValueError("BQ_MAX_BYTES_BILLED must be a positive integer.")
    if env.get("GCS_BUCKET", bucket).strip() != bucket:
        raise ValueError(f"GCS_BUCKET must name the existing bucket {bucket}.")
    validate_prediction_target(
        values["VERTEX_ENDPOINT_ID"],
        values["VERTEX_MODEL_ID"],
        values["VERTEX_MODEL_VERSION"],
    )
    for filename in RUNTIME_FILES:
        path = Path(filename)
        if path.parts[0] not in {"agent", "data", "ml"} or path.suffix != ".py":
            raise ValueError(
                f"Only allowlisted runtime Python files can be packaged: {filename}"
            )
    for filename in (*RUNTIME_FILES, *RUNBOOK_SNAPSHOT_FILES, REQUIREMENTS):
        path = ROOT / filename
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"Expected a regular deployment file: {filename}")

    return types.AgentEngineConfig(
        display_name=DISPLAY_NAME,
        identity_type=types.IdentityType.SERVICE_ACCOUNT,
        service_account=f"ops-agent-runtime@{project}.iam.gserviceaccount.com",
        min_instances=0,
        max_instances=1,
        resource_limits={"cpu": "1", "memory": "2Gi"},
        container_concurrency=2,
        python_version="3.12",
        staging_bucket=f"gs://{bucket}",
        gcs_dir_name=f"{STAGING_PREFIX}/{uuid4().hex}",
        requirements=REQUIREMENTS,
        extra_packages=[*RUNTIME_FILES, *RUNBOOK_SNAPSHOT_FILES],
        env_vars={
            **values,
            "BQ_DATASET": "ops_live",
            "BQ_LOCATION": region,
            "OPS_AS_OF": "2026-10-31T04:00:00Z",
            "GCS_BUCKET": bucket,
            "OPS_EVAL_MODE": "0",
            "OPS_EVAL_DIAGNOSTICS": "0",
            "OPS_READ_ONLY": "1",
            SNAPSHOT_FALLBACK_ENV: "1",
            TELEMETRY_ENV: "true",
        },
    )


def build_app(
    env_vars: Mapping[str, str], project: str, region: str
) -> agent_engines.AdkApp:
    """Build the existing root agent before either SDK has initialized a client."""
    os.environ.update(env_vars)
    # The AdkApp constructor copies GOOGLE_API_KEY into its serialized template.
    if os.getenv("GOOGLE_API_KEY"):
        raise ValueError("Unset GOOGLE_API_KEY before deploying with ADC.")
    vertexai.init(project=project, location=region)
    from agent.agent import root_agent
    from agent.tools.incident_tool import incident_tool

    if incident_tool in root_agent.tools or root_agent.before_tool_callback is not None:
        raise ValueError("The root agent was initialized outside read-only mode.")
    return agent_engines.AdkApp(agent=root_agent)


def update_target(configured_id: str, project: str, region: str) -> str:
    """Resolve an explicit runtime in the deployment's project and region."""
    prefix = f"projects/{project}/locations/{region}/reasoningEngines/"
    runtime_id = configured_id.removeprefix(prefix)
    if not re.fullmatch(r"[0-9]+", runtime_id):
        raise ValueError(f"--update requires AGENT_ENGINE_ID for {project}/{region}.")
    return prefix + runtime_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Validate locally.")
    mode.add_argument(
        "--create", action="store_true", help="Create a new managed runtime."
    )
    mode.add_argument(
        "--update",
        action="store_true",
        help="Update the app package on AGENT_ENGINE_ID.",
    )
    args = parser.parse_args()

    load_dotenv(ROOT / ".env", override=False)
    os.chdir(ROOT)  # The SDK preserves relative package paths in its archive.
    try:
        project, region = deployment_location(os.environ)
        configured_id = os.getenv("AGENT_ENGINE_ID", "").strip()
        if args.create and configured_id:
            raise ValueError(
                "AGENT_ENGINE_ID is set. Use --update to update the existing runtime."
            )
        target = update_target(configured_id, project, region) if args.update else None
        deployed_env = {}
        if target:
            client = vertexai.Client(project=project, location=region)
            existing = client.agent_engines.get(name=target).api_resource
            spec = existing.spec
            if (
                existing.display_name != DISPLAY_NAME
                or spec is None
                or spec.service_account
                != f"ops-agent-runtime@{project}.iam.gserviceaccount.com"
                or spec.deployment_spec is None
            ):
                raise ValueError(
                    "The configured runtime does not match this deployment."
                )
            deployed_env = {
                entry.name: entry.value for entry in spec.deployment_spec.env or []
            }
            if spec.deployment_spec.secret_env:
                raise ValueError(
                    "--update would replace the runtime's existing secret references."
                )

        if deployed_env.get("GCP_REGION", region) != region:
            raise ValueError(
                "The runtime's deployed GCP_REGION must match the target region."
            )

        config = deployment_config(
            os.environ
            | {key: deployed_env[key] for key in REQUIRED_ENV if deployed_env.get(key)}
        )
        unexpected = deployed_env.keys() - config.env_vars.keys()
        if unexpected:
            raise ValueError(
                f"--update would replace unrecognized runtime settings: {', '.join(sorted(unexpected))}"
            )
        app = build_app(config.env_vars, project, region)
        cloudpickle.dumps(app)
        if args.dry_run:
            env = config.env_vars
            print(f"Offline preflight passed for {config.display_name}.")
            print(f"Project: {project}")
            print(f"Runtime region: {region}")
            print(f"Runtime service account: {config.service_account}")
            print(f"BigQuery dataset: {env['BQ_DATASET']} ({env['BQ_LOCATION']})")
            print(f"Simulated operational time: {env['OPS_AS_OF']} (UTC)")
            print(
                f"Vertex endpoint: projects/{project}/locations/{env['GCP_REGION']}"
                f"/endpoints/{env['VERTEX_ENDPOINT_ID']} (configuration checked offline)"
            )
            print(
                f"Vertex model: {env['VERTEX_MODEL_ID']} ({env['VERTEX_MODEL_VERSION']})"
            )
            print(f"Minimum runtime instances: {config.min_instances}")
            print("Incident creation: disabled")
            print(f"Staging bucket: {config.staging_bucket}")
            print(
                f"Package: {len(RUNTIME_FILES)} allowlisted Python files, "
                f"{len(RUNBOOK_SNAPSHOT_FILES)} runbook snapshots and the requirements file. "
                "Local .env and credential files are excluded."
            )
            return

        if target:
            package_config = config.model_dump(
                include={
                    "staging_bucket",
                    "gcs_dir_name",
                    "requirements",
                    "extra_packages",
                    "python_version",
                    "env_vars",
                },
                exclude_none=True,
            )
            deployed = client.agent_engines.update(
                name=target, agent=app, config=package_config
            )
        else:
            client = vertexai.Client(project=project, location=region)
            for existing in client.agent_engines.list():
                if existing.api_resource.display_name == DISPLAY_NAME:
                    raise ValueError(
                        f"Runtime already exists: {existing.api_resource.name}"
                    )
            deployed = client.agent_engines.create(agent=app, config=config)
        name = deployed.api_resource.name
        print(f"Runtime resource: {name}")
        print(f"Runtime ID: {name.rsplit('/', 1)[-1]}")
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()

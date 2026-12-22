"""Check runtime packaging, update safeguards, and the managed read-only boundary."""

import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from agent.tools import incident_tool
from deployment import deploy
from deployment.deploy import ROOT, deployment_config

PROJECT = "example-deployment-project"
REGION = "europe-west1"
BUCKET = f"{PROJECT}-ops-artifacts"
SERVICE_ACCOUNT = f"ops-agent-runtime@{PROJECT}.iam.gserviceaccount.com"

SETTINGS = {
    "GOOGLE_CLOUD_PROJECT": PROJECT,
    "GOOGLE_CLOUD_LOCATION": "global",
    "GEMINI_MODEL": "gemini-3.5-flash",
    "GCP_REGION": "europe-west1",
    "BQ_MAX_BYTES_BILLED": "1000000000",
    "VERTEX_ENDPOINT_ID": "123",
    "VERTEX_MODEL_ID": "456",
    "VERTEX_MODEL_VERSION": "v2",
    "FIRESTORE_DATABASE": "ops-incidents",
    "FIRESTORE_COLLECTION": "incidents",
}


def test_deployment_configuration():
    config = deployment_config(
        {
            **SETTINGS,
            "GOOGLE_APPLICATION_CREDENTIALS": "local-credentials",
            "OPS_READ_ONLY": "0",
            "OPS_EVAL_MODE": "1",
            "OPS_EVAL_DIAGNOSTICS": "1",
            "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT": "EVENT_ONLY",
        }
    )
    assert config.env_vars.keys() == (SETTINGS.keys() - {"GOOGLE_CLOUD_PROJECT"}) | {
        "BQ_DATASET",
        "BQ_LOCATION",
        "GCS_BUCKET",
        "OPS_AS_OF",
        "OPS_READ_ONLY",
        "OPS_EVAL_MODE",
        "OPS_EVAL_DIAGNOSTICS",
        deploy.SNAPSHOT_FALLBACK_ENV,
        deploy.TELEMETRY_ENV,
    }
    assert config.env_vars[deploy.TELEMETRY_ENV] == "true"
    assert config.env_vars[deploy.SNAPSHOT_FALLBACK_ENV] == "1"
    assert config.env_vars["OPS_READ_ONLY"] == "1"
    assert (
        config.env_vars["OPS_EVAL_MODE"]
        == config.env_vars["OPS_EVAL_DIAGNOSTICS"]
        == "0"
    )
    assert (
        config.min_instances,
        config.max_instances,
        config.container_concurrency,
    ) == (
        0,
        1,
        2,
    )
    assert config.resource_limits == {"cpu": "1", "memory": "2Gi"}
    with pytest.raises(ValueError, match="VERTEX_ENDPOINT_ID"):
        deployment_config({**SETTINGS, "VERTEX_ENDPOINT_ID": ""})
    with pytest.raises(ValueError, match="numeric IDs"):
        deployment_config({**SETTINGS, "VERTEX_ENDPOINT_ID": "placeholder"})
    with pytest.raises(ValueError, match="VERTEX_MODEL_VERSION must be v2"):
        deployment_config({**SETTINGS, "VERTEX_MODEL_VERSION": "v1"})


def test_packaged_agent_imports_with_only_read_only_tools(tmp_path):
    """Import a clean copy of the bundled files to catch dependencies on the local checkout."""
    config = deployment_config(SETTINGS)
    assert {name for name in config.extra_packages if name.endswith(".md")} == {
        "data/runbooks/payment-degradation.md",
        "data/runbooks/predictive-risk.md",
        "data/runbooks/incident-management.md",
    }
    for filename in config.extra_packages:
        assert filename.startswith(("agent/", "data/", "ml/"))
        assert filename != "data/generate_data.py"
        target = tmp_path / filename
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / filename, target)

    subprocess.run(
        [
            sys.executable,
            "-E",
            "-c",
            """
import sys
from pathlib import Path
from unittest.mock import Mock

from google.api_core.exceptions import Forbidden

from agent.agent import root_agent
from agent.tools import runbook_tool
import agent.agent as module

assert Path(module.__file__).resolve().is_relative_to(Path.cwd())
assert {tool.__name__ for tool in root_agent.tools} == {
    "query_ops_data", "predict_incident_risk", "get_runbook",
}
assert root_agent.before_tool_callback is None
assert "data.generate_data" not in sys.modules

client = Mock()
runbook_tool.storage.Client = client
blob = client.return_value.bucket.return_value.blob.return_value
blob.download_as_text.side_effect = Forbidden("Denied in mock")
runbook = runbook_tool.get_runbook("RB-001")
assert runbook["status"] == "ok"
assert runbook["source_uri"] == "bundle://data/runbooks/payment-degradation.md"
assert runbook["version"] == "1.0"
assert "3.4 P1 incident" in runbook["content"]
""",
        ],
        cwd=tmp_path,
        env={**os.environ, **config.env_vars, "PYTHON_DOTENV_DISABLED": "1"},
        check=True,
        timeout=60,
    )


def test_read_only_blocks_write_before_using_firestore(monkeypatch):
    monkeypatch.setenv("OPS_READ_ONLY", "1")
    monkeypatch.setenv("OPS_EVAL_MODE", "0")

    def unexpected_client(**_kwargs):
        pytest.fail("Read-only agent attempted to initialize a Firestore client")

    monkeypatch.setattr(incident_tool.firestore, "Client", unexpected_client)
    assert (
        incident_tool._write_incident({}, ("project", "database", "collection"), None)[
            "status"
        ]
        == "read_only_blocked"
    )


@pytest.mark.parametrize("already_exists", [False, True])
def test_create_checks_for_duplicate_and_reports_resource(
    monkeypatch, capsys, already_exists
):
    name = f"projects/{PROJECT}/locations/{REGION}/reasoningEngines/123"
    runtime = SimpleNamespace(
        api_resource=SimpleNamespace(display_name=deploy.DISPLAY_NAME, name=name)
    )

    def create(*, agent, config):
        assert not already_exists
        assert agent == "test app"
        assert config.service_account == SERVICE_ACCOUNT
        return runtime

    engines = SimpleNamespace(
        list=lambda: [runtime] if already_exists else [],
        create=create,
    )
    monkeypatch.setattr(
        deploy.vertexai, "Client", lambda **_: SimpleNamespace(agent_engines=engines)
    )
    monkeypatch.setattr(deploy, "load_dotenv", lambda *_, **__: None)
    monkeypatch.setattr(deploy, "build_app", lambda *_: "test app")
    monkeypatch.setattr(deploy.os, "chdir", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["deploy.py", "--create"])
    monkeypatch.delenv("AGENT_ENGINE_ID", raising=False)
    monkeypatch.setenv("GCS_BUCKET", BUCKET)
    for key, value in SETTINGS.items():
        monkeypatch.setenv(key, value)

    if already_exists:
        with pytest.raises(SystemExit, match="2"):
            deploy.main()
        assert name in capsys.readouterr().err
    else:
        deploy.main()
        assert capsys.readouterr().out.splitlines() == [
            f"Runtime resource: {name}",
            "Runtime ID: 123",
        ]


@pytest.mark.parametrize("has_deployed_env", [False, True])
def test_update_repackages_explicit_read_only_runtime(
    monkeypatch, capsys, has_deployed_env
):
    target = f"projects/{PROJECT}/locations/{REGION}/reasoningEngines/123"
    deployed_env = {
        "OPS_READ_ONLY": "1",
        "GEMINI_MODEL": "deployed-model",
        "GOOGLE_CLOUD_LOCATION": "global",
        deploy.TELEMETRY_ENV: "false",
    }
    if not has_deployed_env:
        deployed_env = {}
    spec = SimpleNamespace(
        service_account=SERVICE_ACCOUNT,
        deployment_spec=SimpleNamespace(
            env=[SimpleNamespace(name=k, value=v) for k, v in deployed_env.items()],
            secret_env=None,
        ),
    )
    runtime = SimpleNamespace(
        api_resource=SimpleNamespace(
            name=target, display_name=deploy.DISPLAY_NAME, spec=spec
        )
    )

    def build_app(env, project, region):
        assert (project, region) == (PROJECT, REGION)
        assert env["GEMINI_MODEL"] == (
            "deployed-model" if has_deployed_env else SETTINGS["GEMINI_MODEL"]
        )
        assert env["OPS_READ_ONLY"] == "1"
        return "test app"

    def update(*, name, agent, config):
        assert name == target
        assert agent == "test app"
        assert config.keys() == {
            "staging_bucket",
            "gcs_dir_name",
            "requirements",
            "extra_packages",
            "python_version",
            "env_vars",
        }
        assert config["env_vars"]["OPS_READ_ONLY"] == "1"
        assert config["env_vars"]["OPS_EVAL_MODE"] == "0"
        assert config["env_vars"]["GCS_BUCKET"] == BUCKET
        assert config["env_vars"][deploy.TELEMETRY_ENV] == "true"
        assert config["env_vars"][deploy.SNAPSHOT_FALLBACK_ENV] == "1"
        return runtime

    engines = SimpleNamespace(get=lambda *, name: runtime, update=update)
    monkeypatch.setattr(
        deploy.vertexai, "Client", lambda **_: SimpleNamespace(agent_engines=engines)
    )
    monkeypatch.setattr(deploy, "load_dotenv", lambda *_, **__: None)
    monkeypatch.setattr(deploy, "build_app", build_app)
    monkeypatch.setattr(deploy.os, "chdir", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["deploy.py", "--update"])
    monkeypatch.setenv("AGENT_ENGINE_ID", "123")
    monkeypatch.setenv("GCS_BUCKET", BUCKET)
    for key, value in SETTINGS.items():
        monkeypatch.setenv(key, value)

    deploy.main()
    assert f"Runtime resource: {target}" in capsys.readouterr().out
    with pytest.raises(ValueError, match="requires AGENT_ENGINE_ID"):
        deploy.update_target(
            "projects/other/locations/europe-west1/reasoningEngines/123",
            PROJECT,
            REGION,
        )

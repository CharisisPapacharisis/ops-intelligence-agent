"""Check how live policy reads and deployment snapshots are selected and reported."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Forbidden, NotFound
from google.auth.exceptions import DefaultCredentialsError

from agent.tools import runbook_tool


@pytest.fixture
def cloud_storage(monkeypatch):
    monkeypatch.setenv("GCS_BUCKET", "example-runbook-bucket")
    monkeypatch.delenv(runbook_tool.SNAPSHOT_FALLBACK_ENV, raising=False)
    client = Mock()
    monkeypatch.setattr(runbook_tool.storage, "Client", client)
    bucket = client.return_value.bucket.return_value
    return client, bucket, bucket.blob.return_value


@pytest.mark.parametrize(
    ("runbook_id", "filename", "title"),
    [
        ("RB-001", "payment-degradation.md", "Payment Degradation Runbook"),
        ("RB-002", "predictive-risk.md", "Predictive Incident Risk Runbook"),
        ("RB-003", "incident-management.md", "Incident Management Runbook"),
    ],
)
def test_retrieves_known_runbook_and_metadata(
    cloud_storage, runbook_id, filename, title
):
    client, bucket, blob = cloud_storage
    content = (
        Path(__file__).resolve().parents[1] / "data" / "runbooks" / filename
    ).read_text(encoding="utf-8")
    blob.download_as_text.return_value = content
    blob.generation = 123456789
    result = runbook_tool.get_runbook(runbook_id)
    client.return_value.bucket.assert_called_once_with("example-runbook-bucket")
    bucket.blob.assert_called_once_with(f"runbooks/{filename}")
    bucket.get_blob.assert_not_called()
    blob.download_as_text.assert_called_once_with(
        encoding="utf-8", timeout=runbook_tool.DOWNLOAD_TIMEOUT_SECONDS
    )
    assert result == {
        "status": "ok",
        "runbook_id": runbook_id,
        "title": title,
        "version": "1.0",
        "content": content,
        "source_uri": f"gs://example-runbook-bucket/runbooks/{filename}",
        "generation": "123456789",
    }
    json.dumps(result)


@pytest.mark.parametrize(
    "runbook_id", ["RB-004", "../payment-degradation.md", "gs://bucket/object"]
)
def test_unsupported_id_does_not_access_storage(cloud_storage, runbook_id):
    client, _, _ = cloud_storage
    result = runbook_tool.get_runbook(runbook_id)
    assert result["error"]["code"] == "unsupported_runbook"
    client.assert_not_called()


def test_missing_document_has_no_substitute(cloud_storage):
    _, _, blob = cloud_storage
    blob.download_as_text.side_effect = NotFound("missing")
    result = runbook_tool.get_runbook("RB-001")
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "runbook_not_found"
    assert "content" not in result
    blob.download_as_text.assert_called_once()


def test_managed_runbook_access_requests_only_the_storage_read_scope(
    cloud_storage, monkeypatch
):
    client, _, blob = cloud_storage
    monkeypatch.setenv("OPS_READ_ONLY", "1")
    blob.download_as_text.return_value = "# Current policy\n\nRunbook ID: RB-001\n"
    assert runbook_tool.get_runbook("RB-001")["status"] == "ok"
    client.assert_called_once_with(
        client_options={"scopes": (runbook_tool.STORAGE_READ_SCOPE,)}
    )


@pytest.mark.parametrize(("read_only", "evaluation"), [("0", "0"), ("1", "1")])
def test_snapshot_is_unavailable_for_local_writes_or_evaluation(
    cloud_storage, monkeypatch, read_only, evaluation
):
    _, _, blob = cloud_storage
    monkeypatch.setenv("OPS_READ_ONLY", read_only)
    monkeypatch.setenv("OPS_EVAL_MODE", evaluation)
    monkeypatch.setenv(runbook_tool.SNAPSHOT_FALLBACK_ENV, "1")
    blob.download_as_text.side_effect = Forbidden("Denied in mock")
    result = runbook_tool.get_runbook("RB-001")
    assert result["error"]["code"] == "runbook_unavailable"
    assert "content" not in result


@pytest.mark.parametrize("runbook_id", [["RB-001"], {"id": "RB-001"}])
def test_malformed_id_returns_structured_error(cloud_storage, runbook_id):
    client, _, _ = cloud_storage
    result = runbook_tool.get_runbook(runbook_id)
    assert result["status"] == "error"
    assert result["runbook_id"] is None
    assert result["error"]["code"] == "unsupported_runbook"
    client.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        Forbidden("private details"),
        TimeoutError("private details"),
    ],
)
def test_download_failures_are_safe(cloud_storage, failure, capsys):
    _, _, blob = cloud_storage
    blob.download_as_text.side_effect = failure
    result = runbook_tool.get_runbook("RB-001")
    assert result["status"] == "unavailable"
    assert "content" not in result
    assert "private details" not in json.dumps(result)
    diagnostic = capsys.readouterr().err
    assert "private details" not in diagnostic
    assert "runbook_id=RB-001 step=object download" in diagnostic
    assert f"error_type={type(failure).__name__}" in diagnostic
    if isinstance(failure, Forbidden):
        assert "status_code=403" in diagnostic


def test_missing_credentials_are_reported_without_internal_details(cloud_storage):
    client, _, _ = cloud_storage
    client.side_effect = DefaultCredentialsError("private details")
    result = runbook_tool.get_runbook("RB-003")
    assert result["status"] == "unavailable"
    assert "private details" not in json.dumps(result)


def test_storage_diagnostic_extracts_caller_without_raw_message(cloud_storage, capsys):
    _, _, blob = cloud_storage
    caller = "runtime@example-project.iam.gserviceaccount.com"
    blob.download_as_text.side_effect = Forbidden(
        f"{caller} does not have storage.objects.get access. private details",
        errors=[{"reason": "forbidden"}],
        response=Mock(headers={"x-guploader-uploadid": "safe-request-id"}),
    )
    result = runbook_tool.get_runbook("RB-001")
    diagnostic = capsys.readouterr().err
    assert result["error"]["code"] == "runbook_unavailable"
    assert f"api_reason=forbidden caller={caller}" in diagnostic
    assert "storage_request_id=safe-request-id" in diagnostic
    assert "private details" not in diagnostic


def test_missing_optional_metadata_remains_null(cloud_storage):
    _, _, blob = cloud_storage
    blob.download_as_text.return_value = "# Current policy\n\nRunbook ID: RB-001\n"
    blob.generation = None
    result = runbook_tool.get_runbook("RB-001")
    assert result["title"] == "Current policy"
    assert result["version"] is None
    assert result["generation"] is None


def test_rejects_mismatched_document_id(cloud_storage):
    _, _, blob = cloud_storage
    blob.download_as_text.return_value = "# Wrong policy\n\nRunbook ID: RB-003\n"
    result = runbook_tool.get_runbook("RB-001")
    assert result["error"]["code"] == "invalid_runbook"
    assert "content" not in result

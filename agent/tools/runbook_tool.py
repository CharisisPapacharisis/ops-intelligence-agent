"""Retrieve an approved runbook with a read-only deployment snapshot fallback."""

import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from google.api_core.exceptions import (
    Forbidden,
    GoogleAPICallError,
    GoogleAPIError,
    NotFound,
)
from google.auth.exceptions import GoogleAuthError
from google.cloud import storage

from agent.operational_config import evaluation_mode_enabled, read_only_enabled

RUNBOOKS = {
    "RB-001": ("payment-degradation.md", "Payment Degradation Runbook"),
    "RB-002": ("predictive-risk.md", "Predictive Incident Risk Runbook"),
    "RB-003": ("incident-management.md", "Incident Management Runbook"),
}
DOWNLOAD_TIMEOUT_SECONDS = 20
STORAGE_READ_SCOPE = "https://www.googleapis.com/auth/devstorage.read_only"
SNAPSHOT_DIRECTORY = Path("data/runbooks")
SNAPSHOT_FALLBACK_ENV = "OPS_RUNBOOK_SNAPSHOT_FALLBACK"


def _storage_error_details(exc: Exception) -> tuple[str | None, str | None]:
    """Extract the API reason and caller while omitting the raw error message."""
    if not isinstance(exc, GoogleAPICallError):
        return None, None
    legacy_reasons = (
        detail.get("reason") for detail in exc.errors if isinstance(detail, dict)
    )
    reason = next(
        (
            value
            for value in (exc.reason, *legacy_reasons)
            if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_]{1,80}", value)
        ),
        None,
    )
    caller = re.search(
        r"\b([\w.-]+@[\w.-]+\.gserviceaccount\.com)\s+"
        r"(?:does not have|lacks)\s+storage\.objects\.get\b",
        str(exc.message),
    )
    return reason, caller[1] if caller else None


def _failure(status: str, runbook_id: str | None, code: str, message: str) -> dict:
    """Return a structured failure without exposing storage exception details."""
    return {
        "status": status,
        "runbook_id": runbook_id,
        "error": {"code": code, "message": message},
    }


def get_runbook(runbook_id: str) -> dict:
    """Retrieve the full policy for one known operations runbook.

    Choose RB-001 for payment degradation, escalation thresholds, and
    evidence requirements. Choose RB-002 to interpret an incident risk
    score and its limitations. Choose RB-003 for incident creation,
    operator confirmation, and duplicate handling.

    Args:
        runbook_id: One of RB-001, RB-002, or RB-003.

    Returns:
        The Markdown document with its title, version, source URI,
        and generation when available, or a structured error.
    """
    if not isinstance(runbook_id, str) or runbook_id not in RUNBOOKS:
        return _failure(
            "error",
            runbook_id if isinstance(runbook_id, str) else None,
            "unsupported_runbook",
            "Choose RB-001, RB-002, or RB-003.",
        )

    load_dotenv()
    bucket_name = os.getenv("GCS_BUCKET", "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]+[a-z0-9]", bucket_name):
        return _failure(
            "error",
            runbook_id,
            "invalid_configuration",
            "Set GCS_BUCKET to a bucket name.",
        )

    filename, fallback_title = RUNBOOKS[runbook_id]
    object_name = f"runbooks/{filename}"
    source_uri = f"gs://{bucket_name}/{object_name}"
    generation = None
    snapshot_used = False
    read_only = read_only_enabled()
    step = "client initialization"
    try:
        client = (
            storage.Client(client_options={"scopes": (STORAGE_READ_SCOPE,)})
            if read_only
            else storage.Client()
        )
        blob = client.bucket(bucket_name).blob(object_name)
        step = "object download"
        content = blob.download_as_text(
            encoding="utf-8", timeout=DOWNLOAD_TIMEOUT_SECONDS
        )
        generation = str(blob.generation) if blob.generation is not None else None
    except NotFound:
        return _failure(
            "unavailable",
            runbook_id,
            "runbook_not_found",
            "The requested runbook was not found.",
        )
    except (GoogleAPIError, GoogleAuthError, TimeoutError, UnicodeError) as exc:
        api_reason, caller = _storage_error_details(exc)
        headers = getattr(getattr(exc, "response", None), "headers", {})
        request_id = headers.get("x-guploader-uploadid") or ""
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,256}", request_id):
            request_id = None
        print(
            f"Runbook retrieval failed: runbook_id={runbook_id} step={step} "
            f"error_type={type(exc).__name__} status_code={getattr(exc, 'code', None)} "
            f"api_reason={api_reason} caller={caller} storage_request_id={request_id}",
            file=sys.stderr,
            flush=True,
        )
        if not (
            isinstance(exc, Forbidden)
            and read_only
            and os.getenv(SNAPSHOT_FALLBACK_ENV) == "1"
            and not evaluation_mode_enabled()
        ):
            return _failure(
                "unavailable",
                runbook_id,
                "runbook_unavailable",
                "Could not read the requested runbook from Cloud Storage.",
            )
        snapshot = SNAPSHOT_DIRECTORY / filename
        try:
            content = (Path(__file__).resolve().parents[2] / snapshot).read_text(
                encoding="utf-8"
            )
        except (OSError, UnicodeError):
            return _failure(
                "unavailable",
                runbook_id,
                "snapshot_unavailable",
                "The approved runbook snapshot could not be read.",
            )
        source_uri = f"bundle://{snapshot.as_posix()}"
        snapshot_used = True

    document_id = re.search(r"^Runbook ID:[ \t]*(\S+)", content, re.MULTILINE)
    version = re.search(r"^Version:[ \t]*([^\r\n]+)", content, re.MULTILINE)
    if (
        not content.strip()
        or (document_id and document_id[1] != runbook_id)
        or (
            snapshot_used and (not document_id or not version or not version[1].strip())
        )
    ):
        return _failure(
            "unavailable",
            runbook_id,
            "invalid_runbook",
            "The retrieved document is empty or has invalid runbook metadata.",
        )
    heading = re.search(r"^#[ \t]+([^\r\n]+)", content, re.MULTILINE)
    return {
        "status": "ok",
        "runbook_id": runbook_id,
        "title": heading[1].strip() if heading else fallback_title,
        "version": version[1].strip() or None if version else None,
        "content": content,
        "source_uri": source_uri,
        "generation": generation,
    }

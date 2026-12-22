# Agent Development Instructions

## Project context

This project demonstrates an evaluation-driven operations intelligence agent combining predictive ML, Gemini reasoning, evidence grounding and managed deployment on Google Cloud.

Read README.md and docs/architecture.md before making architectural changes.

## Development principles

- Prioritize readability, simplicity and architectural clarity.
- Prefer managed Google Cloud capabilities over custom implementations.
- Avoid unnecessary abstractions, dependencies and design patterns.
- Implement only the requested functionality.
- Do not introduce additional architectural components without approval.
- Keep documentation consistent with the implementation.

## Technical conventions

- Use Python 3.12 and uv for dependency management.
- Use straightforward, typed Python functions.
- Use pytest for tests and Ruff for linting.
- Use Terraform for supported Google Cloud infrastructure.
- Use environment variables for environment-specific configuration.
- Never commit credentials, secrets, Terraform state or local environment files.

## Architecture constraints

- Maintain a single ADK agent.
- Retrieve operational metrics from BigQuery.
- Obtain predictive risk scores from the deployed ML model, not the LLM.
- Ground factual claims in identifiable evidence.
- Require explicit user confirmation before creating incidents.
- Preserve the separation between mutable operational data and frozen evaluation data.
- Keep evaluation scenarios reproducible.

## Implementation workflow

- Inspect the existing implementation before modifying files.
- Keep changes small and focused on the requested feature.
- Preserve unrelated existing changes.
- Add or update relevant tests.
- Run applicable verification commands.
- Do not deploy cloud resources, apply Terraform, commit or push without explicit approval.

## Review workflow

When asked to review:

- Operate in review-only mode unless explicitly instructed otherwise.
- Inspect the current Git diff and relevant surrounding code.
- Evaluate correctness, security, architectural consistency and test coverage.
- Identify concrete findings with file and line references.
- Distinguish blocking issues from optional improvements.
- Do not modify files during review.

## Verification

Run the applicable commands:

- uv run pytest
- uv run ruff check .
- uv run ruff format --check .
- terraform fmt -check -recursive
- terraform validate

Run Terraform commands from the Terraform directory when applicable.

## Task completion

Summarize:

- Changes implemented.
- Files modified.
- Tests and verification results.
- Remaining limitations or concerns.
- Any manual steps required.

Do not claim that tests or deployments succeeded unless they were actually executed.
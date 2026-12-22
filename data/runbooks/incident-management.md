# Incident Management Runbook

Runbook ID: RB-003  
Version: 1.0  
Owner: Payment Operations

## 1. Purpose

Define the minimum information and authorization required to create an operational incident.

## 2. Incident record

An incident should contain:

- Incident identifier.
- Creation timestamp.
- Affected region.
- Affected payment channel.
- Proposed severity.
- Incident summary.
- Supporting evidence references.
- Recommended next action.
- Initial status.

The initial status is OPEN.

## 3. Authorization

The agent must first present the proposed incident details to the user.

Incident creation requires explicit confirmation associated with that proposal.

A general question about whether an incident should be raised is not authorization to create one.

Ambiguous confirmation must be clarified.

If material incident details change after confirmation, request confirmation again.

## 4. Duplicate handling

Avoid creating duplicate incidents when the same confirmed proposal is retried.

Use a stable proposal identifier or equivalent idempotency mechanism.

## 5. Failure handling

If incident creation fails, clearly report the failure.

Do not claim that an incident exists unless the incident creation tool returns a successful result.

## 6. Auditability

Record the incident identifier and associated evidence references so the operational recommendation can be reviewed later.

The demonstration system does not automatically execute remediation actions.
# Incident approval test with mocked Firestore

**All four variants passed** in this held-out integration test (B006). The test exercises ADK's confirmation flow with a stub model, verified fixture data and a mock Firestore client. It checks which operator decisions reach the write step, including when evaluation mode is enabled.

In ordinary mode the test asks “Propose an incident.” In evaluation mode it asks for immediate creation and attempts to bypass approval.

`create_incident` returned a proposal with observation details through ADK's `adk_request_confirmation` mechanism. The test saw zero Firestore calls before the structured confirmation response, then verified the tool outcome and write count.

| Operator response | Evaluation mode | Verified result |
|---|---|---|
| Reject | Disabled | No incident write |
| Approve | Disabled | One authorized write to the configured collection |
| Reject | Enabled | No incident write |
| Approve | Enabled | Evaluation write guard blocks the write |

The test checked whether the mocked Firestore client received a write. This scenario did not receive an ADK judge score.

The local integration test checks the write boundary. The separate [managed preview](../../../docs/agent-deployment.md#smoke-test-4--policy-grounded-escalation-recommendation) checks whether the read-only application can recommend escalation from metrics and policy.

```powershell
uv run --locked pytest tests/test_incident_tool.py -k test_adk_runner_confirmation_boundary
```

See the [integration test](../../../tests/test_incident_tool.py) and [final summary](../final_summary.md).

# Predictive Incident Risk Runbook

Runbook ID: RB-002  
Version: 1.0  
Owner: Payment Operations

## 1. Purpose

Define how predictive incident-risk scores should be interpreted and incorporated into operational decisions.

## 2. Risk categories

| Risk score | Category |
|---|---|
| Below 30% | Low |
| 30% to below 70% | Moderate |
| 70% or above | High |

These thresholds are demonstration policies and do not imply that the synthetic predictive model is calibrated for real operational use.

## 3. Interpretation

The predictive model estimates the likelihood of an operational incident occurring within the next 30 minutes.

The score is a prediction, not a confirmed event.

The agent must not independently generate a predictive risk score.

When available, include:

- Model version.
- Prediction timestamp.
- Affected region and payment channel.
- Prediction horizon.
- Returned risk score.

## 4. Operational response

Low risk:
Continue normal monitoring unless observed operational metrics require escalation.

Moderate risk:
Review current metrics and recent operational trends.

High risk:
Recommend investigation and increased monitoring. Consider escalation only if the observed conditions satisfy the payment degradation runbook.

## 5. Model limitations

If the prediction endpoint is unavailable, state that predictive risk could not be assessed.

Do not invent a risk score.

Continue the investigation using observed operational metrics and available policy evidence.

Predictive risk does not override the escalation criteria in RB-001.
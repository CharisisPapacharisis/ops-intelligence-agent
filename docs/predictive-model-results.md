# Incident risk model results

On the same later synthetic payments, XGBoost v2 raised **129 false alerts versus 407 for v1**. It also flagged **81 of 116 positive windows versus 87 for v1**. The trade-off is less unnecessary on-call review and more missed windows. V2 adds trailing-hour and baseline-relative features to the earlier model's 15-minute metrics. Both models were trained on Vertex AI using the same data in time order. [How the training examples are built](predictive-ml-workflow.md#what-one-example-looks-like)

Each prediction row represents one region and payment channel at a point in time. Its label describes whether the following 30 minutes met the demo's failure criteria. Nearby forecast windows can overlap, so a count of positive windows can include multiple observations of the same event. [Label and split SQL](../data/sql/ml_training.sql)

The model cutoff flags the next 30 minutes for attention. The runbook's escalation decision depends on observed payment volume, failure rate, how far it exceeds the historical rate, and how long it stays elevated. A high score can prompt investigation, and escalation still requires the observed conditions. [Payment degradation runbook](../data/runbooks/payment-degradation.md#3-escalation-policy)

## Threshold selection

We compared cutoffs from 0.1 to 0.5 in steps of 0.1 on the same 1,799 earlier prediction rows reserved for tuning. For each model, we chose the cutoff with the highest validation F1 among those tested. F1 balances precision (how often alerts are correct) and recall (how many positive windows the model flags).

| Model | Chosen cutoff | Validation F1 |
|---|---:|---:|
| v1 | 0.4 | 0.071 |
| v2 | 0.5 | 0.133 |

Each model can need a different cutoff to balance false alerts and missed windows. The scores indicate risk, and their values cannot be read as incident probabilities. We fixed both cutoffs before testing on the later data.

## Held-out results

The later test split contained 2,224 prediction rows, including 116 positive windows.

| Model | Cutoff | Accuracy | Precision | Recall | F1 | Average precision | Positive windows flagged | Positive windows missed | False alerts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| v1 | 0.4 | 80.4% | 17.6% | 75.0% | 0.285 | 0.687 | 87 | 29 | 407 |
| v2 | 0.5 | 92.6% | 38.6% | 69.8% | 0.497 | 0.672 | 81 | 35 | 129 |

V2 had higher precision and F1 at its selected cutoff. V1 had slightly higher average precision, which evaluates the ranking across cutoffs. With only 116 positive windows, even a model that issued zero alerts would be 94.8% accurate. The alert counts and recall show what an operator would actually see at the deployed threshold.

## Artifacts and reproduction

Download the trained models and export the frozen test data using the [training and serving workflow](predictive-ml-workflow.md#reproduce-training-and-serving). The optional [machine-readable comparison](../evaluation/results/predictive-ml-comparison.json) records the threshold grid and ordered features. Generated artifacts stay under the ignored `ml/artifacts/` directory.

To reproduce the fixed-threshold comparison from the repository root with the cloud models downloaded and `data/generated/ml/test.csv` present, use a fresh output directory to preserve the original report.

```powershell
make ml-evaluate-test V1_THRESHOLD=0.4 V2_THRESHOLD=0.5 EVAL_OUTPUT=ml/artifacts/evaluation-cloud-reproduction
```

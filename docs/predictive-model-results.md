# Incident risk model results

This comparison uses the two Vertex AI–trained models from `dataset-v1`. Both models were evaluated on the same chronological validation and held-out test splits. V1 uses six features from the latest 15-minute window and its historical baseline. V2 adds four features covering the trailing hour and ratios to baseline.

## Threshold selection

We compared cutoffs from 0.1 to 0.5 in steps of 0.1 on the same 1,799 validation observations. For each model, we chose the cutoff with the highest validation F1 among those tested. F1 balances precision (how often alerts are correct) and recall (how many incidents the model catches).

| Model | Chosen cutoff | Validation F1 |
|---|---:|---:|
| v1 | 0.4 | 0.071 |
| v2 | 0.5 | 0.133 |

The models produce different score distributions, so using one numeric cutoff for both can lead to different alert trade-offs. These cutoffs are operating points on class-weighted model scores. Their values do not imply calibrated incident probabilities. We froze both cutoffs before evaluating the held-out test split.

## Held-out results

The test split contained 2,224 observations, including 116 incidents.

| Model | Cutoff | Accuracy | Precision | Recall | F1 | Average precision | Incidents caught | Incidents missed | False alerts |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| v1 | 0.4 | 80.4% | 17.6% | 75.0% | 0.285 | 0.687 | 87 | 29 | 407 |
| v2 | 0.5 | 92.6% | 38.6% | 69.8% | 0.497 | 0.672 | 81 | 35 | 129 |

At the chosen cutoffs, v2 raised **278 fewer false alerts** and caught **6 fewer incidents**. V2 had higher F1 at its operating point. V1 had slightly higher average precision, which evaluates the ranking across cutoffs.

## Artifacts and reproduction

The model files evaluated locally came from the following object keys in the private artifacts bucket.

- v1 `models/v1/run-001/model/model.bst`
- v2 `models/v2/run-001/model/model.bst`

The [saved comparison](../evaluation/results/predictive-ml-comparison.json) preserves the validation threshold grid, ordered feature lists, and held-out metrics for both models. Generated model files, feature schemas, training metrics, and full comparison reports stay local under the Git-ignored `ml/artifacts/` directory. [Artifact and comparison targets](../Makefile) · [Evaluator](../ml/evaluate.py)

To reproduce the fixed-threshold comparison from the repository root with the cloud models downloaded and `data/generated/ml/test.csv` present, use a fresh output directory to preserve the original report.

```powershell
make ml-evaluate-test V1_THRESHOLD=0.4 V2_THRESHOLD=0.5 EVAL_OUTPUT=ml/artifacts/evaluation-cloud-reproduction
```

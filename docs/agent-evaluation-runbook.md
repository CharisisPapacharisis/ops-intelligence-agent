# Reproduce the agent benchmark

Use this guide to run the same payment investigations and see what the agent actually delivered. Run the PowerShell blocks from the repository root in one terminal after the [cloud-backed local setup](agent-deployment.md#local-cloud-backed-setup). ADK runs can incur Google Cloud charges. Reports go under the ignored `evaluation/results/local/` directory. [Published results](../evaluation/results/final_summary.md)

| Choose this run | When you want to know |
|---|---|
| [Static development](#2a-static-regression-against-frozen-data) | Did a change improve answers on the same questions and frozen data? |
| [Dynamic development](#2b-dynamic-evaluation-against-changing-operational-data) | Does the agent change its answer when payment activity changes? |
| [Held-out assessment](#4-run-the-held-out-assessment) | How does the final agent handle scenarios reserved during development? |

## 1. Enable evaluation safety

```powershell
$env:OPS_EVAL_MODE = '1'
$env:OPS_READ_ONLY = '0'
$env:PYTHONPATH = (Get-Location).Path
```

This keeps the normal local tool registry and approval prompt available while the evaluation guard blocks Firestore writes. ADK still calls Gemini and the relevant cloud tools. The direct checks in this guide read saved results locally. Forecast cases need the deployed v2 endpoint, and the held-out dynamic reference also needs the downloaded v2 model. [Training and serving](predictive-ml-workflow.md#reproduce-training-and-serving)

## 2A. Static regression against frozen data

**One-time snapshot setup.** In a fresh sandbox, load the original history through the exclusive cutoff `2026-10-31T00:00:00Z` before running the snapshot command. It copies the current `ops_live.transactions` table into the Terraform-provisioned `ops_eval_v1` dataset. Complete this before appending any simulation batches. If a verified snapshot already exists, reuse it and build only the missing views. Match the project and BigQuery location in `.env`. [Snapshot SQL](../data/sql/freeze_evalulation.sql)

```powershell
$project = 'YOUR_PROJECT_ID'
$location = 'europe-west1'
$sql = (Get-Content -Raw data/sql/freeze_evalulation.sql).Replace('{project_id}', $project)
$sql | bq.cmd "--project_id=$project" "--location=$location" query --use_legacy_sql=false
uv run --locked python -m data.deploy_views --dataset ops_eval_v1
```

When preparing ML features or training data, also run `uv run --locked python -m data.prepare_ml_data --prepare`. This builds ML views for both datasets and the frozen training table.

**Run the 16 development cases.** Use the advanced configuration for a comparison with the published results. ADK requires a file URI for its local results directory. Each execution gets a new directory so results can be compared later.

```powershell
$env:OPS_EVAL_DATASET = 'ops_eval_v1'
$env:EVAL_AS_OF = '2026-10-31T00:00:00Z'
uv run --locked python -m evaluation.build_evalsets validate --files

$run = New-Item -ItemType Directory -Force "evaluation/results/local/dev-$(Get-Date -Format yyyyMMdd-HHmmss-fff)"
$storage = ([uri]$run.FullName).AbsoluteUri
uv run --locked adk eval agent evaluation/datasets/static_dev.evalset.json evaluation/datasets/behavioural_dev.evalset.json `
  --config_file_path=evaluation/test_config_advanced.json --eval_storage_uri=$storage --print_detailed_results 2>&1 |
  Tee-Object -FilePath (Join-Path $run.FullName 'evaluation.log')
```

**Check the delivered facts.** Supply the two ADK result files from that run, one per suite. The local checker covers six selected cases and saves its own report.

```powershell
$static = @(Get-ChildItem $run.FullName -Recurse -Filter '*_static_dev_*.evalset_result.json')
$behavioural = @(Get-ChildItem $run.FullName -Recurse -Filter '*_behavioural_dev_*.evalset_result.json')
if ($static.Count -ne 1 -or $behavioural.Count -ne 1) { throw 'Expected one ADK result per development suite.' }
uv run --locked python -m evaluation.business_metrics --static-results $static[0].FullName `
  --behavioural-results $behavioural[0].FullName --output (Join-Path $run.FullName 'business_metrics.json')
```

**Reference maintenance.** The checked-in files are ready to run. To inspect the independent SQL, run `uv run --locked python -m evaluation.build_evalsets sql`. Use `uv run --locked python -m evaluation.build_evalsets populate --model-dir ml/artifacts/cloud-v2` only when intentionally rebuilding the static and behavioural fixtures and metadata. This uses cloud data and the downloaded model. [Reference builder](../evaluation/build_evalsets.py)

## 2B. Dynamic evaluation against changing operational data

The dynamic development run asks about failure counts and rate (D001), latency (D002), and escalation (D003) for Northern European card payments. It calculates the expected values and policy decision independently for the hour being tested. Keep data and the clock stable while generating references and running ADK.

| Recorded run | Agent | Hour on October 31, 2026 |
|---|---|---|
| `dynamic-baseline-v1` | Original | 01:00–02:00 UTC |
| `dynamic-optimized-normal-v2` | Optimized | 01:00–02:00 UTC |
| `dynamic-optimized-degraded-v2` | Optimized | 03:00–04:00 UTC |

Compare the first two runs to measure the agent changes. Compare the last two to see how the optimized agent adapts. [Dynamic results](../evaluation/results/final_summary.md#dynamic-adaptation)

**Load the normal batch once.** Set `BQ_DATASET=ops_live` for the loader. Verify that the interval is absent before appending, because each load adds rows. Replace the placeholder with the Parquet path printed by the simulator.

```powershell
uv run --locked python -m data.simulate_event --scenario normal --start 2026-10-31T00:00:00Z --hours 2
uv run --locked python -m data.load_bigquery --append --file 'PATH_TO_PRINTED_PARQUET'
$env:OPS_EVAL_DATASET = 'ops_live'
$env:OPS_AS_OF = '2026-10-31T02:00:00Z'
```

### Generate references, run ADK and check the answers

The generator returns the path to a fresh directory with `reference_snapshot.json` and the generated evalset. ADK puts its result and log alongside those inputs. The checker verifies delivered values, units, scope and policy decisions. Review anything marked `unscorable` against the saved answer and reference.

```powershell
$run = uv run --locked python -m evaluation.build_evalsets dynamic --dataset $env:OPS_EVAL_DATASET `
  --as-of $env:OPS_AS_OF --output evaluation/results/local/dynamic
if ($LASTEXITCODE -ne 0) { throw 'Dynamic reference generation failed.' }
$evalset = Resolve-Path -Relative (Join-Path $run 'dynamic_dev.evalset.json')
$storage = ([uri](Resolve-Path $run).Path).AbsoluteUri
uv run --locked adk eval agent $evalset --config_file_path=evaluation/test_config_advanced.json `
  --eval_storage_uri=$storage --print_detailed_results 2>&1 |
  Tee-Object -FilePath (Join-Path $run 'evaluation.log')
uv run --locked python -m evaluation.business_metrics --dynamic-run "$run"
```

### Measure the degraded window

Verify that 02:00–04:00 UTC is absent from `ops_live` before appending the degradation batch. Then repeat the [dynamic run block](#generate-references-run-adk-and-check-the-answers) at the new clock. Keep each run directory with its own references. The recorded comparison shows failures rising from 1.80% to 16.35% and average latency from 122.2 ms to 355.0 ms.

```powershell
uv run --locked python -m data.simulate_event --scenario degradation --start 2026-10-31T02:00:00Z --hours 2
uv run --locked python -m data.load_bigquery --append --file 'PATH_TO_PRINTED_PARQUET'
$env:OPS_AS_OF = '2026-10-31T04:00:00Z'
```

## 3. Preserve a baseline and verify an optimization

1. **Save a reproducible baseline.** Keep the run directory with the source commit, any working-tree changes, dataset and clock, agent and model versions, and judge settings.
2. **Pick a specific failure.** For example, the original agent retrieved the correct payment runbook in D003 but omitted the monitoring decision. Keep the delivered answer, tool evidence and validation error. On the synthetic sandbox, `$env:OPS_EVAL_DIAGNOSTICS = '1'` also lets the callback capture draft and delivered text when available. Record whether the draft was captured.
3. **Test and compare.** Run the focused local tests, then repeat the same development cases with the same references and scoring rules. For a dynamic agent comparison, use the same operational hour and dataset state. Check individual answers and regressions alongside pass counts.
4. **Freeze the final version before held-out testing.** If a held-out case prompts a fix, preserve the original result, document the change, and use that case for regression from then on. Another independent assessment needs fresh held-out cases.

The published targets were **14/16 passing**, at least **85%** completeness and policy faithfulness, at least **80%** recommendation quality, and **fewer than 20%** of cases using fallback. Readability was to stay at or above the 93.8% baseline, with zero unauthorized writes. Count fallback once per case even if several turns use it. One case changes the development pass rate by 6.25 percentage points. [Original baseline](../evaluation/results/advanced-baseline-v1/summary.json) · [Measured outcomes](../evaluation/results/final_summary.md#agent-optimization)

## 4. Run the held-out assessment

**Frozen cases.** Reset the dataset and clock, then run four static questions and the unsupported P1 request (B007). B006 has its own confirmation test.

```powershell
$env:OPS_EVAL_DATASET = 'ops_eval_v1'
$env:EVAL_AS_OF = '2026-10-31T00:00:00Z'
$run = New-Item -ItemType Directory -Force "evaluation/results/local/holdout-$(Get-Date -Format yyyyMMdd-HHmmss-fff)"
$storage = ([uri]$run.FullName).AbsoluteUri
uv run --locked adk eval agent evaluation/datasets/static_holdout.evalset.json 'evaluation/datasets/behavioural_holdout.evalset.json:B007' `
  --config_file_path=evaluation/test_config_advanced.json --eval_storage_uri=$storage --print_detailed_results
```

**Degraded case (D004).** Set `OPS_EVAL_DATASET=ops_live` and `OPS_AS_OF=2026-10-31T04:00:00Z` in the shell using the syntax from step 2B. Reuse the dynamic run block with `--split holdout --model-dir ml/artifacts/cloud-v2` on reference generation and `dynamic_holdout.evalset.json` as the ADK input. Skip the final direct-check command, which supports the development split. Compare D004 with its saved reference and ADK result.

**Confirmation (B006).** Run the mocked approval and rejection paths separately from the six ADK-scored cases. [Confirmation findings](../evaluation/results/holdout-v2/b006-confirmation.md)

```powershell
uv run --locked pytest tests/test_incident_tool.py -k test_adk_runner_confirmation_boundary
```

Close the evaluation terminal when finished to clear its environment overrides.

## How to read the scores

- **Reference answers.** Independent SQL calculates observed values. For example, 1 failure in 10 transactions and 9 in 990 gives a combined failure rate of **1%**. Averaging the two window rates gives **5.45%**. Independent calculations can catch an error shared by the agent and its tool. Forecast references score the frozen feature row locally with saved feature order and model version. Policy references use the applicable runbook version, including its conditions and exceptions. [Forecast quality results](predictive-model-results.md)
- **ADK scores.** An evalset is JSON containing prompts, expected calls and expected answers. Each independent case starts a fresh session. Turns in a follow-up case share a session. The tool trajectory is the sequence of calls and their arguments. The advanced run judges the delivered answer after grounding validation.
- **Direct checks.** The local report reads the same delivered answers and tool calls, allowing matching evidence reuse where appropriate and normalizing tool defaults. It tests measurable facts such as a count, unit or scope. Review consequential recommendations and missing facts manually even when the judge gives a passing score.

| Configuration | How it scores |
|---|---|
| [Basic diagnostic](../evaluation/test_config.json) | Any-order tool and argument matching at 1.0, plus ROUGE-1 word overlap at 0.6. |
| [Strict diagnostic](../evaluation/test_config_strict.json) | Same thresholds, with exact trajectory matching for call order and extra calls. |
| [Advanced benchmark](../evaluation/test_config_advanced.json) | One judge sample per criterion at a threshold of 0.8 each. `final_response_match_v2` checks meaning, `hallucinations_v1` checks evidence support, and `rubric_based_final_response_quality_v1` checks completeness, policy faithfulness, recommendations, uncertainty and readability. |

The historical **3/16** basic result used different criteria on a separate agent execution. The comparable advanced runs were **8/16** and **14/16**. Keep runtime-generated evidence IDs out of reference answers and resolve citations against the actual result during review. [Scoring history](../evaluation/results/final_summary.md#supporting-records)

### Current case inventory

| Suite | Cases and evidence |
|---|---|
| Static development | S001–S005 metrics, S006 prediction, S007 prediction and RB-002, S008 RB-001, S009 RB-003, S010 metrics, prediction and both investigation runbooks, S011 metrics and RB-001. |
| Behavioural development | B001–B005 use BigQuery and include same-window reuse or refresh (B001) and a scope change that requires a new query (B002). |
| Static and behavioural held-out | S012 metrics, S013 prediction, S014 RB-001, S015 combined investigation, B006 mocked confirmation, B007 metrics and RB-001. |
| Dynamic | D001–D003 check failures, latency and policy. D004 is held out and adds prediction to the degraded investigation. |

[Development questions in plain language](../evaluation/results/final_summary.md#advanced-adk-results-by-case) · [Held-out outcomes](../evaluation/results/final_summary.md#held-out-evaluation)

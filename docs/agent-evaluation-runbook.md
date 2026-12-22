# Run the agent benchmark in PowerShell

Run these commands from the repository root in a fresh PowerShell session with the project environment and Application Default Credentials available. Choose the static workflow for repeatable regression or the dynamic workflow for changing operational conditions. The [benchmark design guide](agent-grounding-and-evaluation.md#three-experiments-for-regression-evaluation) explains the case selection and scoring methods.

New runs write under the ignored `evaluation/results/local/` directory. The [curated results](../evaluation/results/final_summary.md) preserve earlier failures, references, and baseline comparisons. Keep a reviewed copy of any new run you want to publish, including its configuration, scope, and evidence.

## 1. Enable evaluation safety

```powershell
$env:OPS_EVAL_MODE = "1"
$env:OPS_READ_ONLY = "0"
$env:PYTHONPATH = (Get-Location).Path
```

Evaluation mode blocks Firestore incident writes for either dataset. Keeping `OPS_READ_ONLY=0` uses the ordinary local tool registry under the evaluation write guard. Native ADK runs still call Gemini and may read BigQuery or Cloud Storage or invoke the prediction endpoint. The advanced configuration also makes judge calls. Offline validation and scoring of saved responses use local files.

## 2A. Static regression against frozen data

Use the saved reference answers to check how the agent performs against the same transactions and clock across runs.

Terraform provisions the dataset. In a fresh sandbox, create its snapshot after loading the original synthetic history through the exclusive cutoff `2026-10-31T00:00:00Z`, before appending operational batches. The template captures the current source table. Reuse an existing verified snapshot. Build the frozen analytical views, plus both ML views and the training table if preparing prediction references or starting training. Set the same project and location in the local `.env` used by the Python commands. [Snapshot SQL](../data/sql/freeze_evalulation.sql) · [BigQuery snapshot syntax](https://docs.cloud.google.com/bigquery/docs/reference/standard-sql/data-definition-language#create_snapshot_table_statement)

```powershell
$ProjectId = 'YOUR_PROJECT_ID'
$Region = 'europe-west1'
$snapshotSql = (Get-Content -Raw -LiteralPath 'data/sql/freeze_evalulation.sql').Replace('{project_id}', $ProjectId)
$snapshotSql | bq.cmd "--project_id=$ProjectId" "--location=$Region" query --use_legacy_sql=false
uv run --locked python -m data.deploy_views --dataset ops_eval_v1
uv run --locked python -m data.prepare_ml_data --prepare
```

```powershell
$env:OPS_EVAL_DATASET = "ops_eval_v1"
$env:EVAL_AS_OF = "2026-10-31T00:00:00Z"
uv run python -m evaluation.build_evalsets validate --files
```

**Optional reference maintenance.** Validate the static specifications or print the independent SQL for inspection. Run `populate` only when deliberately rebuilding the checked-in fixtures. It reads cloud data, scores the downloaded v2 model locally and rewrites static and behavioural development and held-out evalsets and metadata. The deployed v2 endpoint is needed for live prediction cases in `adk eval`. [Reference builder](../evaluation/build_evalsets.py)

```powershell
uv run python -m evaluation.build_evalsets validate
uv run python -m evaluation.build_evalsets sql
uv run python -m evaluation.build_evalsets populate --model-dir ml/artifacts/cloud-v2
```

**Run the development cases.** Choose the config before starting. Use `evaluation/test_config.json` for tool trajectory and response overlap, or `evaluation/test_config_advanced.json` for semantic match, groundedness and business rubrics. Create a fresh results directory for each execution.

```powershell
$config = "evaluation/test_config_advanced.json"
$run = New-Item -ItemType Directory -Force -Path ("evaluation/results/local/dev-" + (Get-Date -Format "yyyyMMdd-HHmmss-fff"))
$storage = ([uri]$run.FullName).AbsoluteUri
uv run adk eval agent evaluation/datasets/static_dev.evalset.json evaluation/datasets/behavioural_dev.evalset.json `
  --config_file_path=$config --eval_storage_uri=$storage `
  --print_detailed_results 2>&1 | Tee-Object -FilePath (Join-Path $run.FullName "evaluation.log")
```

Score the six supported development cases against the same saved answers. The two paths below select the native results from this run only.

```powershell
$static = @(Get-ChildItem $run.FullName -Recurse -Filter "*_static_dev_*.evalset_result.json")
$behavioural = @(Get-ChildItem $run.FullName -Recurse -Filter "*_behavioural_dev_*.evalset_result.json")
if ($static.Count -ne 1 -or $behavioural.Count -ne 1) { throw "Expected one native result per development suite." }
uv run python -m evaluation.business_metrics --static-results $static[0].FullName `
  --behavioural-results $behavioural[0].FullName --output (Join-Path $run.FullName "business_metrics.json")
```

## 2B. Dynamic evaluation against changing operational data

### Compare the three dynamic runs

| Results directory | Agent | Operational clock on October 31, 2026 |
|---|---|---|
| `dynamic-baseline-v1` | Original | 02:00 UTC |
| `dynamic-optimized-normal-v2` | Optimized | 02:00 UTC |
| `dynamic-optimized-degraded-v2` | Optimized | 04:00 UTC |

Compare the **original and optimized normal runs** to measure the effect of the agent changes. Both use the same operational hour and reference answers.

Compare the **optimized normal and degraded runs** to assess adaptation. The agent and questions stay fixed while the operating conditions change. Use each run's own reference snapshot to check whether its answers reflect the corresponding hour.

![BigQuery results comparing normal and degraded synthetic payment windows](screenshots/02-operational-baseline.png)

_The independent BigQuery comparison shows failure rate rising from 1.80% to 16.35% and average latency from 122.2 ms to 355.0 ms._

| Concept step | What happens in our implementation |
|---|---|
| 1. Select the operational timestamp | Set `OPS_EVAL_DATASET=ops_live` and `OPS_AS_OF=2026-10-31T02:00:00Z`. The reference query and the agent both use the complete hour from 01:00 to 02:00 UTC. |
| 2. Calculate independent references | `evaluation.build_evalsets dynamic` queries transactions and historical baselines to calculate the expected counts, failure rates and latency. It checks RB-001 conditions to establish the expected escalation decision. |
| 3. Build the native ADK evalset | The same builder command pairs the stable D001–D003 questions with those references and expected tool calls in `dynamic_dev.evalset.json`. D004 stays held out. |
| 4. Execute the agent | `adk eval` runs the existing agent at the selected dataset and clock. The agent calls its tools and delivers an answer. Keeping `OPS_EVAL_MODE=1` blocks Firestore writes even while the tools read live data. |
| 5. Apply both kinds of checks | During that run, ADK judges semantic match, groundedness and the business rubrics. Afterward, `evaluation.business_metrics --dynamic-run` checks the same delivered answers against the independent values, units, scope and policy decision. This second check runs locally. |
| 6. Preserve expected and actual results | Each run directory holds `reference_snapshot.json` and the generated evalset alongside the native ADK result (actual tool calls, answers and judge scores), `evaluation.log` and `business_metrics.json`. After the degradation append, repeating the workflow at 04:00 UTC creates a separate record for comparison. |

**Select the source and clock.** Keep evaluation safety enabled from step 1. The baseline uses the latest complete hour ending at 02:00 UTC. D001 checks failures and volume, D002 checks latency and D003 checks the RB-001 escalation decision. D004 is held out.

If the live table ends at the original October 31 cutoff, first generate the normal batch and append the Parquet path printed by the simulator. Use `BQ_DATASET=ops_live` for the loader. Verify the interval is absent before appending. The loader appends rows on each execution. Keep the saved reference snapshots as the authoritative inputs for the recorded scores. [Simulator](../data/simulate_event.py) · [Loader](../data/load_bigquery.py)

```powershell
uv run --locked python -m data.simulate_event --scenario normal --start 2026-10-31T00:00:00Z --hours 2
uv run --locked python -m data.load_bigquery --append --file 'PATH_TO_PRINTED_PARQUET'
```

```powershell
$env:OPS_EVAL_MODE = "1"
$env:OPS_READ_ONLY = "0"
$env:PYTHONPATH = (Get-Location).Path
$env:OPS_EVAL_DATASET = "ops_live"
$env:OPS_AS_OF = "2026-10-31T02:00:00Z"
$runRoot = "evaluation/results/local/dynamic-normal"
```

**Generate references.** The builder creates `$runRoot` automatically and prints the path to a unique child directory containing the evalset and reference snapshot. Capture that path in `$run` for the remaining commands. Keep the source data and clock stable through the agent run.

```powershell
$run = uv run python -m evaluation.build_evalsets dynamic `
  --dataset $env:OPS_EVAL_DATASET --as-of $env:OPS_AS_OF --split dev --output "$runRoot"
if ($LASTEXITCODE -ne 0) { throw "Dynamic reference generation failed." }
$run = (Resolve-Path $run).Path
$evalset = Resolve-Path -Relative (Join-Path $run "dynamic_dev.evalset.json")
$storage = ([uri]$run).AbsoluteUri
```

**Execute D001–D003 with the advanced judges.** The relative evalset path identifies the input file to ADK. The storage URI puts the native structured result beneath the same run directory as its reference snapshot.

```powershell
uv run adk eval agent $evalset `
  --config_file_path=evaluation/test_config_advanced.json `
  --eval_storage_uri=$storage --print_detailed_results 2>&1 |
  Tee-Object -FilePath (Join-Path $run "evaluation.log")
```

**Check the delivered answers locally.** Read `business_metrics.json` beside `reference_snapshot.json`. The checker matches the run IDs and compares delivered values, units, scope and policy outcomes with the independent reference. Review items marked `unscorable` manually.

```powershell
uv run python -m evaluation.business_metrics --dynamic-run "$run"
```

**Measure the degraded window.** When the 02:00–04:00 UTC interval is absent, generate the degradation batch and append its printed Parquet path. Change the clock and repeat the three blocks starting at **Generate references**. Keep the 02:00 results for comparison.

```powershell
uv run --locked python -m data.simulate_event --scenario degradation --start 2026-10-31T02:00:00Z --hours 2
uv run --locked python -m data.load_bigquery --append --file 'PATH_TO_PRINTED_PARQUET'
$env:OPS_AS_OF = "2026-10-31T04:00:00Z"
$runRoot = "evaluation/results/local/dynamic-degraded"
```

Close the evaluation terminal when finished. Subsequent terminals load the project's usual environment.

## 3. Preserve a baseline and verify an optimization

Keep separate results for agent optimization, dynamic adaptation and held-out evaluation. Each run answers a different question about the agent. [Three experiments for regression evaluation](agent-grounding-and-evaluation.md#three-experiments-for-regression-evaluation)

**Before editing**, record the baseline run directory and the behavior you want to improve. For example, D003 retrieved RB-001 successfully but omitted the monitoring decision. Keep its delivered answer and validation error as a concrete regression case. Use the [advanced development targets](agent-grounding-and-evaluation.md#optimization-targets-for-the-advanced-development-benchmark) to decide in advance how you will judge the change.

### Take a local source snapshot

Record the Git commit for each new run and note any working tree changes. For an uncommitted version, take a dated, verified copy from the repository root. The following procedure captures the Python implementation, including prompts and callbacks, in a durable folder outside the repo. Evaluation history, environment files and credentials stay outside the snapshot. The saved run directory separately preserves what the agent actually did. A snapshot taken today records the current working tree. Link it to an earlier run only if the correspondence is verified.

```powershell
$source = (Resolve-Path .\agent).Path
$backup = Join-Path "$env:USERPROFILE\Documents\ops-agent-backups" `
  "agent-before-optimization-$(Get-Date -Format yyyyMMdd-HHmmss)"
$files = @(Get-ChildItem -LiteralPath $source -Recurse -File -Filter *.py |
  Where-Object { $_.FullName -notlike "$source\.adk\*" })
if (!$files.Count) { throw "No agent source files found." }
New-Item -ItemType Directory -Path $backup -ErrorAction Stop | Out-Null
foreach ($file in $files) {
  $relative = $file.FullName.Substring($source.Length + 1)
  $copy = Join-Path $backup $relative
  New-Item -ItemType Directory -Force -Path (Split-Path $copy) -ErrorAction Stop | Out-Null
  Copy-Item -LiteralPath $file.FullName -Destination $copy -ErrorAction Stop
  if ((Get-FileHash -LiteralPath $file.FullName).Hash -ne (Get-FileHash -LiteralPath $copy).Hash) {
    throw "Snapshot verification failed for $relative"
  }
}
"Verified $($files.Count) Python files in $backup"
```

Save the printed path alongside your run notes. To review a change later, set `$backup` to that path if you opened a new terminal. For example:

```powershell
git diff --no-index -- "$backup\grounding.py" ".\agent\grounding.py"
```

Exit code 1 means Git found differences. This comparison works before the first commit.

### Check the outcome

1. **Reproduce the observed failure.** Use the delivered answer, tool evidence and validation error. If the rejected draft was unavailable, record that limitation rather than assuming what it contained.
2. **Test the focused change locally.** Add a regression test for the intended behavior. Run `uv run pytest tests`, `uv run ruff check .` and `uv run ruff format --check .`. Keep confirmation and write-blocking tests passing.
3. **Compare like with like.** Repeat the advanced development run in section 2A with the same frozen cases, references and judge configuration. Save it in a fresh directory. Compare case-level outcomes and deterministic checks alongside aggregate scores, including any previously passing cases that regressed.
4. **Separate code changes from data changes.** For dynamic testing, first compare agent versions at the same clock and data state. Advancing the clock after a degradation append answers a different question: can the agent adapt when the correct business answer changes? Preserve both reference snapshots.
5. **Finish optimization before opening the held-out results.** Use development cases to choose improvements. Freeze the agent version and evaluation criteria before the first held-out execution, and preserve that run as the independent assessment of the finalized agent.

### If a held-out case reveals a critical defect

Fix the defect and record which case exposed it, what changed, and which versions the original and subsequent results represent. Once held-out findings influence optimization, the original set loses its independence for evaluating those changes. Label later runs on those cases as regression checks. Use a fresh, untouched set for another independent assessment.

## 4. Run the held-out assessment

Use the advanced config with the finalized agent. Run the four static cases and B007 at the frozen clock. The `:B007` ADK case selector keeps the mocked B006 scenario out of the native run.

```powershell
$env:OPS_EVAL_MODE = '1'
$env:OPS_READ_ONLY = '0'
$env:PYTHONPATH = (Get-Location).Path
$env:OPS_EVAL_DATASET = 'ops_eval_v1'
$env:EVAL_AS_OF = '2026-10-31T00:00:00Z'
$run = New-Item -ItemType Directory -Path ('evaluation/results/local/holdout-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$storage = ([uri]$run.FullName).AbsoluteUri
uv run --locked adk eval agent evaluation/datasets/static_holdout.evalset.json `
  'evaluation/datasets/behavioural_holdout.evalset.json:B007' `
  --config_file_path=evaluation/test_config_advanced.json --eval_storage_uri=$storage --print_detailed_results
```

For **D004**, use the dynamic reference generation and native ADK commands at `04:00 UTC` with `--split holdout --model-dir ml/artifacts/cloud-v2`, a fresh `$runRoot`, and `dynamic_holdout.evalset.json` in place of `dynamic_dev.evalset.json`. The held-out reference includes a locally scored prediction. The dynamic companion checker supports the development split. Review D004 against its saved reference and native result. Keep B006's mocked confirmation result separate from the six native cases. [Held-out results](../evaluation/results/final_summary.md#held-out-evaluation)

```powershell
uv run --locked pytest tests/test_incident_tool.py -k test_adk_runner_confirmation_boundary
```

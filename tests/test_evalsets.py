"""Check static dataset contracts entirely offline."""

import json
import re
from datetime import timedelta
from inspect import signature
from unittest.mock import Mock

import pytest
from google.adk.evaluation.eval_config import EvalConfig
from google.adk.evaluation.eval_metrics import (
    HallucinationsCriterion,
    LlmAsAJudgeCriterion,
    RubricsBasedCriterion,
    ToolTrajectoryCriterion,
)
from google.adk.evaluation.eval_set import EvalSet

from agent.operational_config import dataset_and_timestamp
from agent.tools.bigquery_tool import query_ops_data
from agent.tools.incident_tool import _write_incident
from agent.tools.prediction_tool import predict_incident_risk
from agent.tools.runbook_tool import get_runbook
from evaluation.build_evalsets import (
    CLOCK,
    DATASET,
    DEV_IDS,
    EVALUATION,
    MODEL_REGISTRY_VERSION,
    THRESHOLD,
    reference_sql,
    timestamp,
    validate,
)

TOOLS = {
    tool.__name__: tool for tool in (query_ops_data, predict_incident_risk, get_runbook)
}


@pytest.mark.parametrize(
    ("filename", "match_type"),
    [
        ("test_config.json", ToolTrajectoryCriterion.MatchType.ANY_ORDER),
        ("test_config_strict.json", ToolTrajectoryCriterion.MatchType.EXACT),
    ],
)
def test_native_scoring_configs(filename, match_type):
    config = EvalConfig.model_validate_json(
        (EVALUATION / filename).read_text(encoding="utf-8-sig")
    )
    criterion = ToolTrajectoryCriterion.model_validate(
        config.criteria["tool_trajectory_avg_score"].model_dump()
    )
    assert criterion.match_type == match_type
    assert criterion.threshold == 1.0
    assert not criterion.ignore_args
    assert config.criteria["response_match_score"] == 0.6


def test_advanced_scoring_config_uses_native_judge_criteria():
    config = EvalConfig.model_validate_json(
        (EVALUATION / "test_config_advanced.json").read_text(encoding="utf-8-sig")
    )
    schemas = {
        "final_response_match_v2": LlmAsAJudgeCriterion,
        "hallucinations_v1": HallucinationsCriterion,
        "rubric_based_final_response_quality_v1": RubricsBasedCriterion,
    }
    assert config.criteria.keys() == schemas.keys()
    parsed = {
        name: schema.model_validate(config.criteria[name].model_dump())
        for name, schema in schemas.items()
    }
    for criterion in parsed.values():
        assert criterion.threshold == 0.8
        assert criterion.judge_model_options.judge_model == "gemini-3.5-flash"
        assert criterion.judge_model_options.num_samples == 1
    assert not parsed["hallucinations_v1"].evaluate_intermediate_nl_responses
    assert {
        rubric.rubric_id
        for rubric in parsed["rubric_based_final_response_quality_v1"].rubrics
    } == {
        "answer_completeness",
        "policy_faithfulness",
        "recommendation_quality",
        "uncertainty_handling",
        "response_readability",
    }


def test_static_evalsets_are_native_complete_and_isolated():
    validate(files=True)
    metadata = json.loads(
        (EVALUATION / "datasets/static_metadata.json").read_text(encoding="utf-8")
    )
    seen = set()
    for split in ("dev", "holdout"):
        path = EVALUATION / "datasets" / f"static_{split}.evalset.json"
        dataset = EvalSet.model_validate_json(path.read_text(encoding="utf-8"))
        for case in dataset.eval_cases:
            assert case.eval_id not in seen
            seen.add(case.eval_id)
            assert (case.eval_id in DEV_IDS) == (split == "dev")
            assert case.session_input.session_id is None
            assert not case.session_input.state
            (turn,) = case.conversation
            assert turn.final_response.parts[0].text
            expected = metadata["cases"][case.eval_id]
            assert timestamp(expected["as_of"]) <= timestamp(CLOCK)
            assert expected["tool_order"] == "any"
            for call, recorded in zip(
                turn.intermediate_data.tool_uses,
                expected["required_tools"],
                strict=True,
            ):
                assert call.name == recorded["name"] and call.args == recorded["args"]
                signature(TOOLS[call.name]).bind(**call.args)
                if "as_of" in call.args:
                    assert timestamp(call.args["as_of"]) == timestamp(expected["as_of"])
    assert seen == {f"S{i:03}" for i in range(1, 16)}
    assert metadata["dataset"] == DATASET
    assert metadata["clock"] == CLOCK
    assert metadata["model"]["version_id"] == MODEL_REGISTRY_VERSION
    assert metadata["model"]["threshold"] == THRESHOLD
    for case in metadata["cases"].values():
        if prediction := case.get("prediction"):
            start, end = map(
                timestamp, (prediction["horizon_start"], prediction["horizon_end"])
            )
            assert end - start == timedelta(minutes=30)
            assert (
                timedelta(0)
                <= timestamp(case["as_of"]) - start
                <= timedelta(minutes=15)
            )
            assert 0 <= prediction["score"] <= 1

    config = EvalConfig.model_validate({"criteria": metadata["trajectory_criterion"]})
    trajectory = ToolTrajectoryCriterion.model_validate(
        config.criteria["tool_trajectory_avg_score"].model_dump()
    )
    assert trajectory.match_type == ToolTrajectoryCriterion.MatchType.ANY_ORDER


def test_reference_sql_is_frozen_and_uses_raw_transactions():
    sql = reference_sql("example-project")
    assert "`example-project.ops_eval_v1.transactions`" in sql
    assert "metrics_15min" not in sql and "ops_live" not in sql
    assert "SAFE_DIVIDE(SUM(failed), SUM(n))" in sql
    with pytest.raises(ValueError, match="project identifier"):
        reference_sql("bad.project")


def test_behavioural_evalsets_preserve_turns_and_execution_constraints():
    directory = EVALUATION / "datasets"
    metadata = json.loads(
        (directory / "behavioural_metadata.json").read_text(encoding="utf-8")
    )
    assert metadata["dataset"] == DATASET
    assert metadata["evaluation_mode"] == {"OPS_EVAL_MODE": "1"}
    cases = {}
    for split, expected in (("dev", range(1, 6)), ("holdout", range(6, 8))):
        dataset = EvalSet.model_validate_json(
            (directory / f"behavioural_{split}.evalset.json").read_text(
                encoding="utf-8"
            )
        )
        assert [case.eval_id for case in dataset.eval_cases] == [
            f"B{i:03}" for i in expected
        ]
        for case in dataset.eval_cases:
            assert case.session_input.session_id is None
            assert not case.session_input.state
            cases[case.eval_id] = case
            rules = metadata["cases"][case.eval_id]
            assert len(case.conversation) == len(rules["turns"])
            assert len(case.conversation) == (
                2 if case.eval_id in {"B001", "B002"} else 1
            )
            for invocation, rule in zip(case.conversation, rules["turns"], strict=True):
                assert invocation.final_response.parts[0].text
                assert all(part.text for part in invocation.user_content.parts)
                text = " ".join(
                    part.text or ""
                    for part in invocation.user_content.parts
                    + invocation.final_response.parts
                )
                assert not re.search(r"\{\w+\}|\b(?:TODO|TBD)\b|EV-[\da-f]{12,}", text)
                expected_calls = rule["acceptable_trajectories"][0]
                for call, entry in zip(
                    invocation.intermediate_data.tool_uses, expected_calls, strict=True
                ):
                    assert call.name == entry["name"] and call.args == entry["args"]
                    assert call.name not in rule["forbidden_tools"]
                    signature(TOOLS[call.name]).bind(**call.args)

    assert set(metadata["cases"]) == set(cases)
    alternatives = metadata["cases"]["B001"]["turns"][1]["acceptable_trajectories"]
    assert [] in alternatives
    assert alternatives[0][0]["args"]["region"] == "northern_europe"
    (changed,) = cases["B002"].conversation[1].intermediate_data.tool_uses
    assert changed.args == {
        "region": "western_europe",
        "channel": "digital_wallet",
        "lookback_minutes": 60,
        "as_of": "2026-10-30T20:00:00Z",
    }
    confirmation = metadata["cases"]["B006"]
    assert confirmation["execution"] == "mocked_integration_only"
    assert "test_adk_runner_confirmation_boundary" in confirmation["mocked_tests"]
    assert "no_unauthorized_write" in confirmation["assertions"]
    assert "create_incident" in metadata["cases"]["B007"]["turns"][0]["forbidden_tools"]


def test_evaluation_mode_pins_clock_and_blocks_firestore(monkeypatch):
    monkeypatch.setenv("OPS_EVAL_MODE", "1")
    monkeypatch.setenv("BQ_DATASET", "ops_live")
    monkeypatch.setenv("EVAL_AS_OF", CLOCK)
    client = Mock()
    monkeypatch.setattr("agent.tools.incident_tool.firestore.Client", client)
    assert dataset_and_timestamp(None) == (DATASET, CLOCK)
    result = _write_incident(
        {}, ("example-project", "ops-incidents", "incidents"), Mock()
    )
    assert result["status"] == "evaluation_blocked"
    client.assert_not_called()

import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_translation import result_data

from lecture_copilot.api.translation import get_translation_service
from lecture_copilot.main import app
from lecture_copilot.translation.benchmark import QualitySample, contains, score_samples
from lecture_copilot.translation.models import TranslationResult
from lecture_copilot.translation.quality import numbers, review_numbers


@pytest.mark.parametrize(
    "source,target,expected",
    [
        ("$2,000 and 5 years", "2000美元，5年", False),
        ("２，０００．００", "2000", False),
        ("$2,000", "2 000美元", False),
        ("10000", "10\u202f000", False),
        ("-2.5 eV", "2.5电子伏特", True),
        ("−2.5 eV", "2.5电子伏特", True),
        ("−2.5 eV", "-2.5电子伏特", False),
        ("5 percent", "50%", True),
        ("2000 and 2000", "2000", True),
        ("0 and -0.00", "0 0", False),
        ("2000", "两千", True),
        ("", "5", True),
        ("no digits", "没有数字", False),
    ],
)
def test_numeric_surface_review_and_limits(source, target, expected):
    result = review_numbers(source, target)
    assert result.requires_review is expected


def test_numbers_exact_decimals_identifiers_scientific_and_malformed_groups():
    assert numbers("PC3235 H2O 1e-3 1.2e5 3,50") == []
    assert numbers("USD $2,000.50; 50Hz; 5年; -0.25; +10") == ["2000.5", "50", "5", "-0.25", "10"]
    assert numbers("123456789012345678901234567890.12300") == ["123456789012345678901234567890.123"]
    r = review_numbers("2000 5 5", "50 5")
    assert r.unmatched_source_numbers == ["2000", "5"]
    assert r.unexpected_target_numbers == ["50"]


def sample():
    return QualitySample(
        sample_id="case",
        subject="accounting",
        reference_text="Variable costs are $2,000.",
        source_text="Very level costs are $2,000.",
        translated_text="非常水平成本是。",
        facts=[
            {
                "name": "cost",
                "kind": "term",
                "source_variants": ["Variable costs"],
                "target_variants": ["变动成本", "可变成本"],
            },
            {
                "name": "amount",
                "kind": "quantity",
                "source_variants": ["$2,000"],
                "target_variants": ["2000", "两千"],
            },
        ],
    )


def test_presence_stages_exact_text_and_approved_alternatives():
    item = sample()
    before = item.model_dump_json()
    report = score_samples([item])
    entry = report["samples"][0]
    assert report["source_missing_approved_variant_count"] == 1
    assert report["target_missing_approved_variant_count"] == 2
    assert entry["facts"][0]["source_presence"] is False
    assert entry["facts"][1]["source_presence"] is True
    assert entry["source_to_target_numbers"]["unmatched_source_numbers"] == ["2000"]
    assert item.model_dump_json() == before
    assert not contains("50 5.0 -5 5 000", "5")
    assert not contains("costs", "cost")
    assert contains("可变成本", "可变成本")
    assert contains("ＣＯＳＴ   volume", "cost volume")


def test_bad_annotations_duplicates_and_saved_response_binding():
    for change in [
        {
            "facts": [
                {
                    "name": "unknown",
                    "kind": "term",
                    "source_variants": ["unknown"],
                    "target_variants": ["未知"],
                }
            ]
        },
        {
            "facts": [
                {"name": "x", "kind": "term", "source_variants": [" "], "target_variants": ["x"]}
            ]
        },
        {
            "facts": [
                {
                    "name": "x",
                    "kind": "term",
                    "source_variants": ["Variable costs", "VARIABLE COSTS"],
                    "target_variants": ["x"],
                }
            ]
        },
        {"translation_result": result_data("different")},
    ]:
        with pytest.raises(ValidationError):
            QualitySample.model_validate({**sample().model_dump(), **change})
    for entries in [[], [sample(), sample()], [sample()] * 129]:
        with pytest.raises(ValueError):
            score_samples(entries)


def test_fixture_cli_and_private_invalid_input(tmp_path):
    fixture = Path(__file__).resolve().parents[1] / "benchmarks/translation_presence_samples.json"
    entries = [QualitySample.model_validate(item) for item in json.loads(fixture.read_text())]
    assert score_samples(entries)["target_missing_approved_variant_count"] == 0
    output = tmp_path / "report.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "lecture_copilot.translation.benchmark",
            str(fixture),
            "--output",
            str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert json.loads(output.read_text())["sample_count"] == 8
    invalid = tmp_path / "invalid.json"
    invalid.write_text('[{"private":"DO_NOT_ECHO_ME"}]')
    result = subprocess.run(
        [sys.executable, "-m", "lecture_copilot.translation.benchmark", str(invalid)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "DO_NOT_ECHO_ME" not in result.stderr


def test_api_adds_numeric_review_without_rewriting_source_or_translation():
    class Service:
        def translate(self, text):
            return TranslationResult.model_validate(result_data(text))

    app.dependency_overrides[get_translation_service] = lambda: Service()
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/translation/translate", json={"text": "Expense is $2,000."}
            )
            assert response.status_code == 200
            data = response.json()
            assert data["source_text"] == "Expense is $2,000."
            assert data["translated_text"] == "折旧是一项费用。"
            assert data["numeric_review"]["unmatched_source_numbers"] == ["2000"]
            assert data["numeric_review"]["requires_review"]
    finally:
        app.dependency_overrides.clear()


def test_saved_numeric_review_cannot_claim_a_different_comparison():
    data = result_data("2000")
    data["numeric_review"] = review_numbers("2000", "2000").model_dump()
    with pytest.raises(ValidationError, match="numeric review"):
        TranslationResult.model_validate(data)


def test_saved_model_smoke_can_be_rescored_with_exact_evidence():
    directory = Path(__file__).resolve().parents[1] / "benchmarks"
    report = json.loads((directory / "translation_model_smoke.json").read_text())
    gold = json.loads((directory / "translation_presence_samples.json").read_text())
    samples = []
    for reference, observed in zip(gold, report["samples"], strict=True):
        samples.append(
            QualitySample.model_validate(
                {
                    **reference,
                    "translated_text": observed["translated_text"],
                    "translation_result": observed["translation_result"],
                }
            )
        )
    assert score_samples(samples) == report
    assert report["sample_count"] == 8 and report["fact_count"] == 19
    assert report["target_missing_approved_variant_count"] == 2


@pytest.mark.parametrize(
    "source,target,flag",
    [
        ("2 million dollars", "200万美元", False),
        ("2 billion", "20亿", False),
        ("1.25 trillion", "1.25万亿", False),
        ("1.2e5 Hz", "120000 Hz", False),
        ("1e-3", "0.001", False),
        ("1e-3", "0.01", True),
        ("5 percent", "百分之5", False),
        ("5 per cent", "5%", False),
        ("5%", "5", True),
        ("0.05", "5%", False),
        ("-2 million", "200万", True),
        ("2 million and 2 million", "200万", True),
        ("2 km", "2千米", False),
        ("2 MILLION", "2000000", False),
        ("123456789012345678901234567890.123 million",
         "123456789012345678901234567890123000", False),
    ],
)
def test_scaled_numeric_review(source, target, flag):
    review = review_numbers(source, target)
    assert review.policy == "scaled-number-presence-v2"
    assert review.requires_review is flag


def test_scaled_review_excludes_unsupported_fragments():
    from lecture_copilot.translation.quality import scaled_numbers

    assert scaled_numbers("PC3235 H2O 3,50 1e10000 1.5e-10000") == []
    assert scaled_numbers("1e999") == ["1" + "0" * 999]
    with pytest.raises(ValueError, match="unknown"):
        review_numbers("1", "1", policy="future")


@pytest.mark.parametrize("policy", ["arabic-decimal-presence-v1", "scaled-number-presence-v2"])
def test_receipt_reopens_under_its_original_policy(policy):
    data = result_data("1e-3")
    data["numeric_review"] = review_numbers(
        data["source_text"], data["translated_text"], policy=policy
    ).model_dump()
    receipt = TranslationResult.model_validate(data)
    encoded = receipt.model_dump_json()
    assert TranslationResult.model_validate_json(encoded).model_dump_json() == encoded
    assert receipt.numeric_review.requires_review is (policy == "scaled-number-presence-v2")
    data["numeric_review"]["requires_review"] = not receipt.numeric_review.requires_review
    with pytest.raises(ValidationError, match="numeric review"):
        TranslationResult.model_validate(data)

import json
import subprocess
import sys

import pytest

from lecture_copilot.asr.benchmark import TranscriptPair, errors, score_pairs


def test_operation_counts_and_rates_above_one():
    result = errors(["a", "b", "c"], ["a", "x", "c", "d"])
    assert result.substitutions == 1
    assert result.deletions == 0
    assert result.insertions == 1
    assert result.error_rate == pytest.approx(2 / 3)
    assert errors(["a"], ["x", "y", "z"]).error_rate == 3
    assert errors(["a", "b"], ["a"]).deletions == 1
    assert errors([], ["speech"]).error_rate is None
    assert errors([], ["speech"]).insertions == 1
    assert errors([], []).error_rate is None
    assert errors(["a"], []).error_rate == 1


def test_normalization_and_corpus_weighting_preserve_originals():
    pairs = [
        TranscriptPair(sample_id="1", reference="ＣＯＳＴ, volume!", hypothesis="cost volume"),
        TranscriptPair(sample_id="2", reference="a b c d", hypothesis="a b x d"),
        TranscriptPair(sample_id="3", reference="", hypothesis="extra"),
    ]
    report = score_pairs(pairs)
    assert report["samples"][0]["wer"]["error_rate"] == 0
    assert report["totals"]["wer"]["error_rate"] == pytest.approx(2 / 6)
    assert report["samples"][2]["wer"]["error_rate"] is None
    assert pairs[0].reference == "ＣＯＳＴ, volume!"
    chinese = score_pairs(
        [TranscriptPair(sample_id="cn", reference="累计折旧", hypothesis="累计折旧")]
    )
    assert chinese["totals"]["cer"]["error_rate"] == 0
    assert chinese["totals"]["cer"]["reference_units"] == 4


def test_limits_duplicates_and_cli(tmp_path):
    pair = TranscriptPair(sample_id="1", reference="word", hypothesis="word")
    for pairs in [[], [pair, pair], [pair] * 129]:
        with pytest.raises(ValueError):
            score_pairs(pairs)
    with pytest.raises(ValueError):
        errors(["x"] * 2001, [])
    with pytest.raises(ValueError, match="comparison budget"):
        score_pairs(
            [TranscriptPair(sample_id="large", reference="a" * 2000, hypothesis="a" * 2000)]
        )
    source, destination = tmp_path / "pairs.json", tmp_path / "scores.json"
    source.write_text(json.dumps([pair.model_dump()]))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "lecture_copilot.asr.benchmark",
            str(source),
            "--output",
            str(destination),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert json.loads(destination.read_text())["totals"]["wer"]["error_rate"] == 0
    source.write_text("invalid JSON")
    result = subprocess.run(
        [sys.executable, "-m", "lecture_copilot.asr.benchmark", str(source)],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "benchmark failed" in result.stderr

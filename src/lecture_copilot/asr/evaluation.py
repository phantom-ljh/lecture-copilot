"""Offline, source-bound comparison of ASR runs on the same reference corpus."""
import argparse
import hashlib
import json
import unicodedata
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from lecture_copilot.asr.benchmark import ErrorCounts, TranscriptPair, normalize, score_pairs
from lecture_copilot.asr.models import TranscriptionResult

MAX_INPUT_BYTES = 4 * 1024 * 1024
MAX_COMPARISON_WORK = 8_000_000
SHA = r'^[0-9a-f]{64}$'


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Provenance(StrictModel):
    dataset: str = Field(min_length=1, max_length=200)
    item: str = Field(min_length=1, max_length=500)
    permission_note: str = Field(min_length=1, max_length=500)


class EvaluationSample(StrictModel):
    sample_id: str = Field(min_length=1, max_length=200)
    audio_sha256: str = Field(pattern=SHA)
    duration_seconds: float = Field(ge=1 / 16000, le=300, allow_inf_nan=False, strict=True)
    reference: str = Field(max_length=20000)
    accent: str = Field(min_length=1, max_length=80)
    subject: str = Field(min_length=1, max_length=80)
    speaker_id: str = Field(min_length=1, max_length=200)
    provenance: Provenance
    terms: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode='after')
    def grounded_terms(self):
        reference = normalize(self.reference).split()
        seen = set()
        for term in self.terms:
            if len(term) > 100 or not normalize(term):
                raise ValueError('terms must contain 1–100 meaningful characters')
            tokens = tuple(normalize(term).split())
            if tokens in seen or not contains(reference, list(tokens)):
                raise ValueError('terms must be unique normalized phrases in the reference')
            seen.add(tokens)
        return self


class EvaluationCorpus(StrictModel):
    schema_version: Literal['1'] = '1'
    language: Literal['en'] = 'en'
    corpus_id: str = Field(min_length=1, max_length=200)
    evidence_kind: Literal['synthetic', 'public', 'consented']
    samples: list[EvaluationSample] = Field(min_length=1, max_length=128)

    @model_validator(mode='after')
    def unique_sources(self):
        if len({s.sample_id for s in self.samples}) != len(self.samples):
            raise ValueError('sample IDs must be unique')
        if len({s.audio_sha256 for s in self.samples}) != len(self.samples):
            raise ValueError('duplicate audio cannot be counted as independent samples')
        return self


class Prediction(StrictModel):
    sample_id: str = Field(min_length=1, max_length=200)
    audio_sha256: str = Field(pattern=SHA)
    status: Literal['completed', 'failed', 'timeout']
    raw_text: str | None = Field(default=None, max_length=20000)
    inference_seconds: float | None = Field(default=None, ge=0, le=86400, allow_inf_nan=False, strict=True)

    @model_validator(mode='after')
    def explicit_outcome(self):
        if self.status == 'completed':
            if self.raw_text is None or self.inference_seconds is None:
                raise ValueError('completed predictions need raw text and measured inference time')
        elif self.raw_text is not None or self.inference_seconds is not None:
            raise ValueError('failed predictions cannot carry scored text or successful inference time')
        return self


class EvaluationRun(StrictModel):
    run_id: str = Field(min_length=1, max_length=200)
    engine: str = Field(min_length=1, max_length=200)
    model_name: str = Field(min_length=1, max_length=200)
    engine_version: str = Field(min_length=1, max_length=100)
    model_sha256: str | None = Field(default=None, pattern=SHA)
    configuration_note: str = Field(min_length=1, max_length=500)
    predictions: list[Prediction] = Field(min_length=1, max_length=128)


class EvaluationRuns(StrictModel):
    schema_version: Literal['1'] = '1'
    runs: list[EvaluationRun] = Field(min_length=1, max_length=8)


def contains(text: list[str], phrase: list[str]) -> bool:
    return any(text[i:i + len(phrase)] == phrase for i in range(len(text) - len(phrase) + 1))


def fingerprint(model: BaseModel) -> str:
    data = json.dumps(model.model_dump(mode='json'), sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(data).hexdigest()


def prediction_from_result(sample: EvaluationSample, result: TranscriptionResult) -> Prediction:
    """Convert validated original ASR output; never score context-corrected text."""
    sample = EvaluationSample.model_validate_json(sample.model_dump_json())
    result = TranscriptionResult.model_validate_json(result.model_dump_json())
    if (result.source.sha256 != sample.audio_sha256 or result.language != 'en'
            or abs(result.duration_seconds - sample.duration_seconds) > 1 / 16000):
        raise ValueError('ASR output does not match the English reference audio')
    return Prediction(sample_id=sample.sample_id, audio_sha256=sample.audio_sha256,
                      status='completed', raw_text=result.raw_text,
                      inference_seconds=result.inference_seconds)


def aggregate(rows: list[dict], samples: dict[str, EvaluationSample]) -> dict:
    metrics = {}
    for name in ('wer', 'cer'):
        counts = {key: sum(row[name][key] for row in rows) for key in
                  ('reference_units', 'substitutions', 'deletions', 'insertions')}
        denominator = counts['reference_units']
        metrics[name] = ErrorCounts(**counts, error_rate=(counts['substitutions'] +
            counts['deletions'] + counts['insertions']) / denominator if denominator else None).model_dump()
    duration = sum(samples[row['sample_id']].duration_seconds for row in rows)
    inference = sum(row['inference_seconds'] for row in rows)
    expected = sum(row['terms']['expected'] for row in rows)
    retained = sum(row['terms']['retained'] for row in rows)
    return {'sample_count': len(rows), **metrics,
            'terms': {'expected': expected, 'retained': retained,
                      'recall': retained / expected if expected else None},
            'audio_seconds': duration, 'inference_seconds': inference,
            'real_time_factor': inference / duration if duration else None}


def evaluate(corpus: EvaluationCorpus, collection: EvaluationRuns) -> dict:
    # Revalidate public domain calls too; model_copy/assignment can bypass validators.
    corpus = EvaluationCorpus.model_validate_json(corpus.model_dump_json())
    collection = EvaluationRuns.model_validate_json(collection.model_dump_json())
    samples = {sample.sample_id: sample for sample in corpus.samples}
    if len({run.run_id for run in collection.runs}) != len(collection.runs):
        raise ValueError('run IDs must be unique')
    indexed = []
    budget = 0
    for run in collection.runs:
        predictions = {p.sample_id: p for p in run.predictions}
        if len(predictions) != len(run.predictions) or set(predictions) != set(samples):
            raise ValueError('every run must explicitly account for every corpus sample exactly once')
        for identifier, prediction in predictions.items():
            if prediction.audio_sha256 != samples[identifier].audio_sha256:
                raise ValueError('prediction audio hash differs from corpus source')
            if prediction.status == 'completed':
                reference, hypothesis = normalize(samples[identifier].reference), normalize(prediction.raw_text)
                for text in (reference, hypothesis):
                    if len(text.split()) > 2000 or len(text.replace(' ', '')) > 2000:
                        raise ValueError('at most 2000 normalized units per transcript')
                budget += (len(reference.split()) * len(hypothesis.split()) +
                           len(reference.replace(' ', '')) * len(hypothesis.replace(' ', '')))
                if budget > MAX_COMPARISON_WORK:
                    raise ValueError('evaluation comparison budget exceeded')
        indexed.append(predictions)
    common = [identifier for identifier in samples
              if all(predictions[identifier].status == 'completed' for predictions in indexed)]
    reports = []
    for run, predictions in zip(collection.runs, indexed):
        # score_pairs has its own smaller batch limit. Score one pair at a time
        # after checking the complete multi-run work budget; aggregate counts once.
        rows = []
        for identifier in common:
            sample, prediction = samples[identifier], predictions[identifier]
            row = score_pairs([TranscriptPair(sample_id=identifier, reference=sample.reference,
                                               hypothesis=prediction.raw_text)])['samples'][0]
            hypothesis = normalize(prediction.raw_text).split()
            row['terms'] = {'expected': len(sample.terms), 'retained': sum(
                contains(hypothesis, normalize(term).split()) for term in sample.terms)}
            row['inference_seconds'] = prediction.inference_seconds
            rows.append(row)
        counts = {status: sum(p.status == status for p in run.predictions)
                  for status in ('completed', 'failed', 'timeout')}
        groups = {}
        for dimension in ('accent', 'subject', 'speaker_id'):
            labels = sorted({getattr(sample, dimension) for sample in corpus.samples})
            groups[dimension] = {label: {
                'corpus_sample_count': sum(getattr(s, dimension) == label for s in corpus.samples),
                **aggregate([row for row in rows
                    if getattr(samples[row['sample_id']], dimension) == label], samples)}
                for label in labels}
        reports.append({'run_id': run.run_id, 'engine': run.engine, 'model_name': run.model_name,
                        'engine_version': run.engine_version, 'model_sha256': run.model_sha256,
                        'configuration_note': run.configuration_note, 'run_sha256': fingerprint(run),
                        'coverage': {**counts, 'total': len(samples),
                                     'completion_rate': counts['completed'] / len(samples)},
                        'outcomes': [{'sample_id': identifier, 'status': predictions[identifier].status}
                                     for identifier in samples],
                        'common_samples': rows, 'common_totals': aggregate(rows, samples),
                        'groups': groups})
    return {'schema_version': '1', 'kind': 'asr_corpus_evaluation',
            'corpus_id': corpus.corpus_id, 'language': corpus.language, 'evidence_kind': corpus.evidence_kind,
            'corpus_sha256': fingerprint(corpus), 'normalization':
            'nfkc-casefold-punctuation-symbols-to-space-v1', 'unicode_version': unicodedata.unidata_version,
            'scoring_scope': 'intersection-of-completed-samples',
            'common_sample_ids': common, 'excluded_sample_ids': [i for i in samples if i not in common],
            'complete_comparison': len(common) == len(samples),
            'source_manifest': [{'sample_id': s.sample_id, 'audio_sha256': s.audio_sha256,
                'duration_seconds': s.duration_seconds, 'accent': s.accent, 'subject': s.subject,
                'speaker_id': s.speaker_id, 'provenance': s.provenance.model_dump()}
                for s in corpus.samples], 'runs': reports}


def read_model(path: Path, model):
    # Bound the read itself; stat followed by read_text is vulnerable to file growth.
    with path.open('rb') as source:
        data = source.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError('input exceeds 4 MiB')
    return model.model_validate_json(data)


def main() -> None:
    parser = argparse.ArgumentParser(description='Compare source-bound ASR runs offline')
    parser.add_argument('corpus', type=Path)
    parser.add_argument('runs', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        report = evaluate(read_model(args.corpus, EvaluationCorpus), read_model(args.runs, EvaluationRuns))
        text = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + '\n'
        if args.output:
            inputs = (args.corpus, args.runs)
            if (args.output.resolve() in tuple(path.resolve() for path in inputs)
                    or args.output.exists() and any(args.output.samefile(path) for path in inputs)):
                raise ValueError('output cannot overwrite input evidence')
            args.output.write_text(text, encoding='utf-8')
        else:
            print(text, end='')
    except (OSError, ValueError):
        # Validation errors contain user text; keep the console failure private.
        parser.exit(2, 'evaluation failed: invalid, oversized or unreadable evidence\n')


if __name__ == '__main__':
    main()

"""Source-bound publisher-caption supervision, review revisions and error triage."""
import argparse
import hashlib
import json
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field, model_validator

from lecture_copilot.asr.audio import AudioError
from lecture_copilot.asr.benchmark import normalize
from lecture_copilot.asr.caption_corpus import CaptionSource
from lecture_copilot.asr.collect import AudioFiles, read_audio
from lecture_copilot.asr.evaluation import (
    EvaluationCorpus,
    EvaluationRuns,
    StrictModel,
    evaluate,
    fingerprint,
    read_model,
)

SHA = r'^[0-9a-f]{64}$'


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class SourceRange(StrictModel):
    sample_id: str = Field(min_length=1, max_length=200)
    source_start_seconds: float = Field(ge=0, allow_inf_nan=False)
    source_end_seconds: float = Field(gt=0, allow_inf_nan=False)
    cue_count: int = Field(ge=1, le=20000)
    audio_sha256: str = Field(pattern=SHA)

    @model_validator(mode='after')
    def ordered(self):
        if not 0 < self.source_end_seconds - self.source_start_seconds <= 30:
            raise ValueError('source range must be 0–30 seconds')
        return self


class ImportEvidence(StrictModel):
    schema_version: Literal['1']
    kind: Literal['public_caption_import']
    source: CaptionSource
    ranges: list[SourceRange] = Field(min_length=1, max_length=128)
    corpus_sha256: str = Field(pattern=SHA)
    audio_files_sha256: str = Field(pattern=SHA)
    reference_reviewed: Literal[False]
    training_performed: Literal[False]
    quality_verified: Literal[False]
    split: Literal['evaluation-only']
    transformations: list[str] = Field(max_length=16)
    limitations: list[str] = Field(max_length=16)
    observation: dict | None = None


class ReviewRevision(StrictModel):
    sample_id: str = Field(min_length=1, max_length=200)
    audio_sha256: str = Field(pattern=SHA)
    original_reference_sha256: str = Field(pattern=SHA)
    replacement: str = Field(min_length=1, max_length=20000)
    reviewer: str = Field(min_length=1, max_length=200)
    method: Literal['human-audio-review', 'assistant-audio-review']
    reviewed_at: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}T', max_length=80)
    evidence_note: str = Field(min_length=1, max_length=500)


class ReviewRevisions(StrictModel):
    schema_version: Literal['1'] = '1'
    corpus_sha256: str = Field(pattern=SHA)
    revisions: list[ReviewRevision] = Field(max_length=128)


class SupervisionPlan(StrictModel):
    schema_version: Literal['1'] = '1'
    corpus_sha256: str = Field(pattern=SHA)
    reference_policy: Literal['publisher-caption-accepted']
    decision_note: str = Field(min_length=1, max_length=500)
    usage: Literal['noncommercial-local-training']
    train_ids: list[str] = Field(min_length=1, max_length=128)
    development_ids: list[str] = Field(min_length=1, max_length=128)
    disputed_ids: list[str] = Field(default_factory=list, max_length=128)
    heldout_media_sha256: str = Field(pattern=SHA)
    heldout_ranges: list[SourceRange] = Field(min_length=1, max_length=128)
    separation_seconds: float = Field(default=30, ge=0, le=300, allow_inf_nan=False)


def bind(corpus: EvaluationCorpus, mapping: AudioFiles, evidence: ImportEvidence):
    if (fingerprint(corpus) != evidence.corpus_sha256
            or fingerprint(mapping) != evidence.audio_files_sha256):
        raise ValueError('import evidence differs from selected manifests')
    identifiers = {s.sample_id for s in corpus.samples}
    for rows in (mapping.files, evidence.ranges):
        ids = [r.sample_id for r in rows]
        if len(ids) != len(set(ids)) or set(ids) != identifiers:
            raise ValueError('every sample needs exactly one mapping and source range')
    ranges = {r.sample_id: r for r in evidence.ranges}
    for sample in corpus.samples:
        row = ranges[sample.sample_id]
        if (sample.audio_sha256 != row.audio_sha256
                or abs(sample.duration_seconds - (row.source_end_seconds - row.source_start_seconds)) > .02
                or sample.provenance.dataset != evidence.source.source_id):
            raise ValueError('sample differs from source evidence')
    return ranges


def export(corpus: EvaluationCorpus, mapping: AudioFiles, evidence: ImportEvidence,
           plan: SupervisionPlan, audio_root: Path, output: Path,
           revisions: ReviewRevisions | None = None) -> dict:
    # Revalidate domain callers as well as CLI callers.
    corpus = EvaluationCorpus.model_validate_json(corpus.model_dump_json())
    mapping = AudioFiles.model_validate_json(mapping.model_dump_json())
    evidence = ImportEvidence.model_validate_json(evidence.model_dump_json())
    plan = SupervisionPlan.model_validate_json(plan.model_dump_json())
    ranges = bind(corpus, mapping, evidence)
    if (not evidence.source.training_approved
            or evidence.source.usage != 'noncommercial-local-training-and-evaluation'):
        raise ValueError('source usage has not been approved for noncommercial training')
    if fingerprint(corpus) != plan.corpus_sha256:
        raise ValueError('plan differs from selected corpus')
    ids = [*plan.train_ids, *plan.development_ids]
    if len(ids) != len(set(ids)) or set(ids) != set(ranges):
        raise ValueError('train/development must partition the corpus exactly once')
    if len(plan.disputed_ids) != len(set(plan.disputed_ids)) or not set(plan.disputed_ids) <= set(ids):
        raise ValueError('invalid disputed samples')
    if evidence.source.media_sha256 == plan.heldout_media_sha256:
        for row in evidence.ranges:
            for holdout in plan.heldout_ranges:
                if (row.source_start_seconds < holdout.source_end_seconds + plan.separation_seconds
                        and row.source_end_seconds > holdout.source_start_seconds - plan.separation_seconds):
                    raise ValueError('training/development overlaps protected evaluation ranges')
    ordered = sorted(evidence.ranges, key=lambda row: row.source_start_seconds)
    for a, b in pairwise(ordered):
        if a.source_end_seconds > b.source_start_seconds:
            raise ValueError('supervision ranges overlap')
    reviewed = {}
    if revisions is not None:
        revisions = ReviewRevisions.model_validate_json(revisions.model_dump_json())
        if revisions.corpus_sha256 != fingerprint(corpus):
            raise ValueError('review revisions are stale')
        reviewed = {r.sample_id: r for r in revisions.revisions}
        if len(reviewed) != len(revisions.revisions) or not set(reviewed) <= set(ids):
            raise ValueError('duplicate or unknown reviewed samples')
        for sample in corpus.samples:
            revision = reviewed.get(sample.sample_id)
            if revision and (revision.audio_sha256 != sample.audio_sha256
                    or revision.original_reference_sha256 != text_hash(sample.reference)):
                raise ValueError('review revision differs from original audio/reference')
    if not set(plan.disputed_ids) <= set(reviewed):
        raise ValueError('disputed source subtitles require an audio review before export')
    if output.exists():
        raise ValueError('output directory must be new')
    root = audio_root.resolve()
    file_map = {r.sample_id: r for r in mapping.files}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='supervision-', dir=output.parent) as temporary:
        stage = Path(temporary) / 'dataset'
        (stage / 'audio').mkdir(parents=True)
        rows = []
        for index, sample in enumerate(corpus.samples):
            data = read_audio(root, file_map[sample.sample_id], sample)
            name = f'audio/clip-{index + 1:03d}.wav'
            (stage / name).write_bytes(data)
            revision = reviewed.get(sample.sample_id)
            text = revision.replacement if revision else sample.reference
            if not normalize(text):
                raise ValueError('empty spoken label needs separate review')
            rows.append({'sample_id': sample.sample_id, 'audio': name,
                         'audio_sha256': sample.audio_sha256,
                         'duration_seconds': sample.duration_seconds,
                         'text': text, 'original_reference': sample.reference,
                         'reference_sha256': text_hash(text),
                         'reference_basis': revision.method if revision else plan.reference_policy,
                         'split': 'train' if sample.sample_id in plan.train_ids else 'development',
                         'source_range': ranges[sample.sample_id].model_dump(mode='json')})
        manifest = {'schema_version': '1', 'kind': 'supervised_asr_dataset',
                    'source': evidence.source.model_dump(mode='json'), 'plan': plan.model_dump(mode='json'),
                    'rows': rows, 'revisions': revisions.model_dump(mode='json') if revisions else None,
                    'model_training_performed': False, 'quality_verified': False,
                    'independent_test_verified': False}
        report = {'schema_version': '1', 'kind': 'supervision_export',
                  'manifest_sha256': text_hash(json.dumps(manifest, sort_keys=True, ensure_ascii=False)),
                  'source_id': evidence.source.source_id, 'source_media_sha256': evidence.source.media_sha256,
                  'source_captions_sha256': evidence.source.captions_sha256,
                  'license_id': evidence.source.license_id, 'license_url': evidence.source.license_url,
                  'attribution': evidence.source.attribution, 'train_samples': len(plan.train_ids),
                  'development_samples': len(plan.development_ids), 'audio_reviewed_samples': len(reviewed),
                  'publisher_caption_accepted_samples': len(rows) - len(reviewed),
                  'model_training_performed': False, 'quality_verified': False,
                  'independent_test_verified': False,
                  'limitations': ['Publisher captions accepted by policy, not personally heard or verified.',
                                  'Same-lecture development/holdout is not an independent lecture test.',
                                  'English ASR supervision does not teach English-to-Chinese translation.']}
        for name, value in [('dataset.json', manifest), ('export-report.json', report)]:
            (stage / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        # Include immutable originals beside the derived labels for review/reproducibility.
        (stage / 'original-corpus.json').write_text(corpus.model_dump_json(indent=2), encoding='utf-8')
        stage.rename(output)
    return report


def adjacent_repetition(text: str) -> bool:
    tokens = normalize(text).split()
    if len(tokens) > 2000:
        raise ValueError('transcript exceeds triage budget')
    return any(tokens[i:i + width] == tokens[i + width:i + 2 * width]
               for width in range(1, 9) for i in range(len(tokens) - 2 * width + 1))


def triage(corpus: EvaluationCorpus, mapping: AudioFiles, evidence: ImportEvidence,
           runs: EvaluationRuns) -> dict:
    ranges = bind(corpus, mapping, evidence)
    report = evaluate(corpus, runs)  # Validate complete coverage, source hashes and work budgets.
    cases = []
    for sample in corpus.samples:
        outputs = [p for run in runs.runs for p in run.predictions if p.sample_id == sample.sample_id]
        completed = [p for p in outputs if p.status == 'completed']
        mismatch = any(normalize(p.raw_text) != normalize(sample.reference) for p in completed)
        source_repeat = adjacent_repetition(sample.reference)
        model_repeat = any(adjacent_repetition(p.raw_text) for p in completed)
        if mismatch or source_repeat or model_repeat or len(completed) != len(outputs):
            cases.append({'sample_id': sample.sample_id, 'audio_sha256': sample.audio_sha256,
                          'reference_sha256': text_hash(sample.reference),
                          'source_range': ranges[sample.sample_id].model_dump(mode='json'),
                          'publisher_caption': sample.reference,
                          'hypotheses': [{'run_id': run.run_id, 'status': p.status, 'raw_text': p.raw_text}
                                         for run in runs.runs for p in run.predictions
                                         if p.sample_id == sample.sample_id],
                          'flags': {'caption_adjacent_repetition': source_repeat,
                                    'asr_adjacent_repetition': model_repeat, 'caption_disagreement': mismatch},
                          'decision': 'audio-review-required; neither publisher nor ASR automatically wins'})
    return {'schema_version': '1', 'kind': 'caption_error_triage',
            'corpus_sha256': fingerprint(corpus), 'cases': cases,
            'evaluation': report, 'automatic_corrections': 0, 'quality_verified': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['export', 'triage'])
    parser.add_argument('--corpus', required=True, type=Path)
    parser.add_argument('--audio-files', required=True, type=Path)
    parser.add_argument('--import-report', required=True, type=Path)
    parser.add_argument('--plan', type=Path)
    parser.add_argument('--audio-root', type=Path)
    parser.add_argument('--reviews', type=Path)
    parser.add_argument('--runs', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        corpus = read_model(args.corpus, EvaluationCorpus)
        mapping = read_model(args.audio_files, AudioFiles)
        evidence = read_model(args.import_report, ImportEvidence)
        if args.action == 'export':
            if args.plan is None or args.audio_root is None:
                raise ValueError('export needs plan and audio root')
            result = export(corpus, mapping, evidence, read_model(args.plan, SupervisionPlan),
                            args.audio_root, args.output,
                            read_model(args.reviews, ReviewRevisions) if args.reviews else None)
        else:
            if args.runs is None:
                raise ValueError('triage needs runs')
            result = triage(corpus, mapping, evidence, read_model(args.runs, EvaluationRuns))
            with args.output.open('x', encoding='utf-8') as handle:
                handle.write(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'completed': args.action, 'model_training_performed': False}))
    except (ValueError, OSError, AudioError):
        parser.exit(2, 'supervision failed: check source evidence, split, reviews and new output\n')


if __name__ == '__main__':
    main()

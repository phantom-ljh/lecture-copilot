"""Paired local domain/accent trials; references never enter provider calls."""
import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from lecture_copilot.asr.audio import ASRFailed, ASRTimeout, ASRUnavailable
from lecture_copilot.asr.collect import AudioFiles, read_audio
from lecture_copilot.asr.evaluation import (
    EvaluationCorpus,
    EvaluationRun,
    EvaluationRuns,
    Prediction,
    evaluate,
    fingerprint,
    prediction_from_result,
    read_model,
)
from lecture_copilot.asr.hint_policy import ASRHintsUnsupported
from lecture_copilot.asr.models import ASRDecodingHints, AudioSource
from lecture_copilot.asr.provider import FasterWhisperProvider


def run(corpus, files, audio_root, models, hints, on_result=None, *, hinted_roles=None, role_hints=None):
    """Verify all inputs before warming models, then rotate paired call order."""
    corpus = EvaluationCorpus.model_validate_json(corpus.model_dump_json())
    files = AudioFiles.model_validate_json(files.model_dump_json())
    if not 2 <= len(models) <= 8 or any(
            not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,79}', name)
            for name in models):
        raise ValueError('two to eight explicit named model roles required')
    hinted_roles = frozenset({'hinted'} if hinted_roles is None else hinted_roles)
    if not hinted_roles <= models.keys():
        raise ValueError('hinted roles must identify selected models')
    identities = {}
    for name, model in models.items():
        # Validate declared identity even if a role never completes a request.
        identity = (model.engine, model.engine_version, model.model_name, model.model_sha256)
        EvaluationRun(run_id=name, engine=identity[0], engine_version=identity[1],
                      model_name=identity[2], model_sha256=identity[3],
                      configuration_note='identity preflight', predictions=[Prediction(
                          sample_id=corpus.samples[0].sample_id,
                          audio_sha256=corpus.samples[0].audio_sha256, status='failed')])
        identities[name] = identity
    indexed = {item.sample_id: item for item in files.files}
    identifiers = {sample.sample_id for sample in corpus.samples}
    if len(indexed) != len(files.files) or set(indexed) != identifiers or set(hints) != identifiers:
        raise ValueError('exactly one audio and explicit hint recipe per sample required')
    root = audio_root.resolve(strict=True)
    recipes = {key: ASRDecodingHints.model_validate(value) for key, value in hints.items()}
    if role_hints is not None and set(role_hints) != hinted_roles:
        raise ValueError('role-specific hints must cover exactly the hinted roles')
    role_recipes = {}
    for name in hinted_roles:
        selected = hints if role_hints is None else role_hints[name]
        if set(selected) != identifiers:
            raise ValueError('role-specific hints must cover every sample exactly')
        role_recipes[name] = {key: ASRDecodingHints.model_validate_json(
            ASRDecodingHints.model_validate(value).model_dump_json())
            for key, value in selected.items()}
    audio = {}
    verified = {}
    for sample in corpus.samples:
        if sample.duration_seconds > 15:
            raise ValueError('short preview domain trials require clips of at most 15 seconds')
        content = read_audio(root, indexed[sample.sample_id], sample)
        audio[sample.sample_id] = AudioSource(
            filename=Path(indexed[sample.sample_id].path).name,
            size_bytes=len(content), sha256=sample.audio_sha256)
        verified[sample.sample_id] = content
    with TemporaryDirectory(prefix='domain-asr-') as directory:
        paths = {}
        for index, sample in enumerate(corpus.samples):
            folder = Path(directory) / str(index)
            folder.mkdir()
            path = folder / audio[sample.sample_id].filename
            path.write_bytes(verified[sample.sample_id])
            paths[sample.sample_id] = path
        return _measure(corpus, audio, paths, models, recipes, on_result, hinted_roles, identities, role_recipes)


def _measure(corpus, audio, paths, models, recipes, on_result, hinted_roles, identities, role_recipes):
    timings, rows = {}, []
    predictions = {name: [] for name in models}
    for name, model in models.items():
        started = time.monotonic()
        model.warmup()
        timings[name] = time.monotonic() - started
    for index, sample in enumerate(corpus.samples):
        roles = list(models)
        order = roles[index % len(roles):] + roles[:index % len(roles)]
        path = paths[sample.sample_id]
        for name in order:
            recipe = role_recipes[name][sample.sample_id] if name in hinted_roles else None
            started = time.monotonic()
            try:
                result = models[name].transcribe(
                    path, audio[sample.sample_id], sample.duration_seconds, 'en',
                    decoding_hints=recipe.model_copy(deep=True) if recipe else None)
            except (ASRHintsUnsupported, ASRTimeout, ASRFailed, ASRUnavailable) as error:
                # Only typed process/provider outcomes are recoverable. Unexpected bugs,
                # malformed receipts and journal errors still abort instead of being scored.
                status = 'timeout' if isinstance(error, ASRTimeout) else 'failed'
                code = ('unsupported_hints' if isinstance(error, ASRHintsUnsupported)
                        else 'timeout' if isinstance(error, ASRTimeout)
                        else 'unavailable' if isinstance(error, ASRUnavailable) else 'failed')
                predictions[name].append(Prediction(sample_id=sample.sample_id,
                    audio_sha256=sample.audio_sha256, status=status))
                row = {'sample_id': sample.sample_id, 'role': name, 'status': status,
                       'failure_code': code, 'source_sha256': sample.audio_sha256,
                       'wall_seconds': time.monotonic() - started, 'native_seconds': None,
                       'transcript_sha256': None, 'decode_timing': None,
                       'hint_sha256': fingerprint(recipe) if recipe else None}
                rows.append(row)
                if on_result is not None:
                    on_result(row, None)
                continue
            wall = time.monotonic() - started
            if result.decoding_hints != recipe or result.corrected_text is not None:
                raise ValueError('provider changed the hint recipe or raw/corrected separation')
            identity = (result.engine, result.engine_version, result.model_name, result.model_sha256)
            if (result.model_sha256 != models[name].model_sha256
                    or result.model_name != models[name].model_name or not result.engine_version):
                raise ValueError('provider result differs from selected model')
            if name in identities and identities[name] != identity:
                raise ValueError('provider identity changed within paired trial')
            identities[name] = identity
            predictions[name].append(prediction_from_result(sample, result))
            rows.append({'sample_id': sample.sample_id, 'role': name, 'status': 'completed',
                         'source_sha256': sample.audio_sha256,
                         'wall_seconds': wall, 'native_seconds': result.inference_seconds,
                         'transcript_sha256': hashlib.sha256(result.raw_text.encode()).hexdigest(),
                         'hint_sha256': fingerprint(recipe) if recipe else None,
                         'decode_timing': result.decode_timing.model_dump()
                         if result.decode_timing else None})
            if on_result is not None:
                on_result(rows[-1], result)
    runs = EvaluationRuns(runs=[EvaluationRun(
        run_id=name, engine=identities[name][0], engine_version=identities[name][1],
        model_name=model.model_name, model_sha256=model.model_sha256,
        configuration_note=json.dumps({
            'beam_size': model.beam_size, 'temperature_zero': model.temperature_zero,
            'short_text_decode': model.short_text_decode, 'cpu_threads': model.cpu_threads,
            'per_sample_hints': name in hinted_roles}, sort_keys=True),
        predictions=predictions[name]) for name, model in models.items()])
    report = evaluate(corpus, runs)
    report.update(kind='paired_domain_asr_trial', items=rows, warmup_seconds_excluded=timings,
                  hint_recipes_sha256={key: fingerprint(value) for key, value in recipes.items()},
                  role_hint_recipes_sha256={name: {key: fingerprint(value)
                      for key, value in items.items()} for name, items in role_recipes.items()},
                  order_policy=f'rotate-{len(models)}-roles-per-sample',
                  hinted_roles=sorted(hinted_roles),
                  reference_used_as_decoding_hints=False,
                  personally_audio_reviewed=False, browser_latency_measured=False,
                  release_approved=False)
    return report, runs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('corpus', 'audio-files', 'audio-root', 'hints', 'baseline', 'candidate', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--hinted-model', choices=('candidate', 'formal'), default='formal',
                        help='model paired with hints; default compares formal with/without hints')
    args = parser.parse_args()
    harness_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    # A fresh private output directory keeps raw receipts out of published reports.
    if args.output.exists():
        raise ValueError('fresh output directory required')
    with args.hints.open('rb') as source:
        content = source.read(4 * 1024 * 1024 + 1)
    if len(content) > 4 * 1024 * 1024:
        raise ValueError('hint recipes exceed 4 MiB')
    hints = json.loads(content)
    baseline = FasterWhisperProvider(args.baseline, beam_size=3, temperature_zero=True,
                                    short_text_decode=True)
    candidate = FasterWhisperProvider(args.candidate, beam_size=3, temperature_zero=True,
                                     short_text_decode=True)
    formal = FasterWhisperProvider(args.baseline, beam_size=5, short_text_decode=True)
    if baseline.model_sha256 == candidate.model_sha256:
        raise ValueError('distinct baseline and candidate weights required')
    corpus = read_model(args.corpus, EvaluationCorpus)
    files = read_model(args.audio_files, AudioFiles)
    args.output.mkdir(parents=True)
    header = {'kind': 'incomplete_until_report_export', 'corpus_sha256': fingerprint(corpus),
              'audio_files_sha256': fingerprint(files), 'hints_file_sha256': hashlib.sha256(content).hexdigest(),
              'measurement_harness_sha256': harness_sha}
    (args.output / 'input-receipt.json').write_text(json.dumps(header, indent=2) + '\n')
    with (args.output / 'private-receipts.jsonl').open('x', encoding='utf-8') as journal:
        def retain(row, result):
            journal.write(json.dumps({'measurement': row, 'result': result.model_dump(mode='json') if result is not None else None},
                                     ensure_ascii=False, allow_nan=False) + '\n')
            journal.flush()
            os.fsync(journal.fileno())
            print(json.dumps({'role': row['role'], 'sample_id': row['sample_id'],
                              'wall_seconds': row['wall_seconds']}), flush=True)
        report, runs = run(corpus, files, args.audio_root,
                           {'baseline': baseline, 'candidate': candidate,
                            'hinted': candidate if args.hinted_model == 'candidate' else formal, 'formal': formal}, hints, retain)
    report['measurement_harness_sha256'] = harness_sha
    for name, value in (('report.json', report), ('private-runs.json', runs.model_dump(mode='json'))):
        with (args.output / name).open('x', encoding='utf-8') as destination:
            json.dump(value, destination, ensure_ascii=False, indent=2, allow_nan=False)
            destination.write('\n')
    print(json.dumps({r['run_id']: r['common_totals'] for r in report['runs']}))


if __name__ == '__main__':
    main()

"""Generate an entirely synthetic contract demo, never real ASR evidence."""
import argparse
import hashlib
import io
import json
import struct
import wave
from pathlib import Path

from lecture_copilot.asr.evaluation import (
    EvaluationCorpus,
    EvaluationRun,
    EvaluationRuns,
    EvaluationSample,
    Prediction,
    evaluate,
)


def build_fixture():
    samples, predictions = [], [[], []]
    clips = {}
    rows = [
        ('accounting', 'Depreciation reduces the book value.', ['depreciation', 'book value'],
         'Depreciation reduces book value.', 'Depreciation reduces the book value.'),
        ('physics', 'The reciprocal lattice has a wave vector.', ['reciprocal lattice', 'wave vector'],
         'The reciprocal has a wave vector.', None),
        ('silence', '', [], '', 'speech'),
    ]
    for index, (subject, reference, terms, first, second) in enumerate(rows):
        stream = io.BytesIO()
        with wave.open(stream, 'wb') as output:
            output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
            output.writeframes(struct.pack('<h', index) * 1600)
        audio = stream.getvalue(); digest = hashlib.sha256(audio).hexdigest()
        clips[subject + '.wav'] = audio
        samples.append(EvaluationSample(sample_id=subject, audio_sha256=digest, duration_seconds=.1,
            reference=reference, accent='synthetic-not-an-accent', subject=subject,
            speaker_id='no-real-speaker', terms=terms, provenance={
                'dataset':'generated-contract-fixture', 'item':subject + '.wav',
                'permission_note':'Generated PCM and invented text; audio contains no spoken reference.'}))
        for engine, text in enumerate((first, second)):
            predictions[engine].append(Prediction(sample_id=subject, audio_sha256=digest,
                status='completed' if text is not None else 'timeout', raw_text=text,
                inference_seconds=.02 if text is not None else None))
    corpus = EvaluationCorpus(corpus_id='synthetic-contract-demo-v1', evidence_kind='synthetic', samples=samples)
    runs = EvaluationRuns(runs=[EvaluationRun(run_id=f'fixture-{i + 1}', engine='synthetic-fixture',
        model_name='no-model', engine_version='1', configuration_note='Invented predictions and timings; no ASR ran.',
        predictions=items) for i, items in enumerate(predictions)])
    return corpus, runs, clips


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--write-audio', action='store_true')
    args = parser.parse_args()
    corpus, runs, clips = build_fixture()
    args.directory.mkdir(parents=True, exist_ok=True)
    for name, data in [('corpus.json', corpus.model_dump(mode='json')),
                       ('runs.json', runs.model_dump(mode='json')),
                       ('report.json', evaluate(corpus, runs))]:
        (args.directory / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if args.write_audio:
        for filename, audio in clips.items():
            (args.directory / filename).write_bytes(audio)


if __name__ == '__main__':
    main()

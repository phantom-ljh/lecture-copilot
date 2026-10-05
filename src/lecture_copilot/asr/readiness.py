"""Read-only single-collection accuracy and service timing report; no new inference."""
import argparse
from pathlib import Path

from lecture_copilot.asr.collect import AudioFiles
from lecture_copilot.asr.compare import compare
from lecture_copilot.asr.evaluation import EvaluationCorpus, read_model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('corpus', type=Path)
    parser.add_argument('audio_files', type=Path)
    parser.add_argument('collection', type=Path)
    parser.add_argument('--audio-root', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    try:
        output = args.output_dir.resolve()
        if any(path.resolve().is_relative_to(output) for path in (args.corpus, args.audio_files)):
            raise ValueError('output cannot contain input manifests')
        compare(read_model(args.corpus, EvaluationCorpus), read_model(args.audio_files, AudioFiles),
                args.audio_root, [args.collection], output, single_run=True)
        print('ASR evidence report saved: comparison.html, report.json and private runs.json; live readiness not certified')
    except KeyboardInterrupt:
        parser.exit(130, 'report interrupted; rerun to regenerate exports\n')
    except Exception:  # noqa: BLE001 - redact private paths, labels and provider details.
        parser.exit(2, 'report failed: invalid, incomplete, oversized or busy evidence/output\n')


if __name__ == '__main__':
    main()

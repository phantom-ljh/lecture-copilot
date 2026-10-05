import json
import sys
from pathlib import Path

from lecture_copilot.summaries.models import MAX_RESULT_BYTES, SummaryInput, SummaryTimeout
from lecture_copilot.summaries.provider import LocalChatSummaryProvider


def main():
    directory = Path(sys.argv[1])
    try:
        manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
        source = SummaryInput.model_validate(manifest['source'])
        provider = LocalChatSummaryProvider(manifest['endpoint'], manifest['model_name'], manifest['timeout_seconds'])
        serialized = provider.summarize(source).model_dump_json()
        if len(serialized.encode('utf-8')) > MAX_RESULT_BYTES:
            raise ValueError('output budget')
    except SummaryTimeout:
        serialized = '{"error":"timeout"}'
    except Exception:  # noqa: BLE001 - isolate private provider diagnostics.
        serialized = '{"error":"failed"}'
    result_file = directory / 'result.json'
    result_file.write_text(serialized, encoding='utf-8')
    result_file.chmod(0o600)


if __name__ == '__main__':
    main()

from lecture_copilot.capture.live import can_translate_open
from lecture_copilot.capture.translations import eligibility
from lecture_copilot.sessions.repository import SessionConflict, SessionNotFound
from lecture_copilot.translation.models import TranslationFailed, TranslationResult


def translate_chunk(repository, service, capture_id, sequence, language, source_sha256):
    transcript = repository.transcript(capture_id, sequence, language)
    if transcript is None:
        raise SessionNotFound
    if transcript.result_sha256 != source_sha256:
        raise SessionConflict
    previous = repository.translation(capture_id, sequence, language)
    if previous:
        return previous
    capture = repository.load(capture_id)
    if capture.state == 'open' and not can_translate_open(capture, sequence, language):
        raise SessionConflict
    if eligibility(transcript) != 'pending':
        raise ValueError('unsupported translation source')
    result = service.translate(transcript.result.raw_text)
    try:
        result = TranslationResult.model_validate_json(result.model_dump_json())
        if result.source_text != transcript.result.raw_text:
            raise ValueError('source mismatch')
    except (ValueError, TypeError, AttributeError) as exc:
        raise TranslationFailed() from exc
    return repository.save_translation(capture_id, sequence, language, source_sha256, result)

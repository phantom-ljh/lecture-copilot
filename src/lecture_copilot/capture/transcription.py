"""An explicitly requested chunk is decoded once and committed without holding a DB lock."""
from lecture_copilot.asr.audio import ASRFailed
from lecture_copilot.asr.models import TranscriptionResult
from lecture_copilot.capture.transcripts import audio_filename, validate_result
from lecture_copilot.sessions.repository import SessionConflict, SessionNotFound


def transcribe_chunk(repository, service, capture_id, sequence, language):
    previous = repository.transcript(capture_id, sequence, language)
    if previous is not None:
        return previous
    saved = repository.begin_decoding(capture_id, sequence, language)
    if saved.state == "open":
        raise SessionConflict
    if not 0 <= sequence < saved.chunk_count:
        raise SessionNotFound
    data = repository.audio(capture_id, sequence)
    if language == "en" and saved.decoding_hints is not None:
        result = service.transcribe(audio_filename(capture_id, sequence), data, language,
                                    decoding_hints=saved.decoding_hints)
    else:
        result = service.transcribe(audio_filename(capture_id, sequence), data, language)
    try:
        result = TranscriptionResult.model_validate_json(result.model_dump_json())
        validate_result(result, capture_id, saved.chunks[sequence], language, saved.decoding_hints)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ASRFailed("ASR source mismatch") from exc
    # Deletion during inference cannot recreate a capture or its result.
    return repository.save_transcript(capture_id, sequence, language, result)

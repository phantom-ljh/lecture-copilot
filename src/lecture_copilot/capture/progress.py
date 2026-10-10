"""One read transaction for source-bound subtitle progress, without transcript/translation text."""
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from lecture_copilot.capture.transcripts import Language, TranscriptIndex
from lecture_copilot.capture.translations import TranslationIndex


class CaptionProgress(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1"] = "1"
    capture_id: UUID
    language: Language
    transcripts: TranscriptIndex
    translations: TranslationIndex | None


def caption_progress(repository, capture_id, language, include_translation):
    connection = repository._connect()
    try:
        with connection:
            connection.execute("BEGIN")
            capture = repository._detail(connection, capture_id)
            transcripts = repository._transcript_index(connection, capture, language)
            translations = (repository._translation_index(connection, capture, language)
                            if include_translation else None)
            return CaptionProgress(capture_id=capture_id, language=language,
                                   transcripts=transcripts, translations=translations)
    finally:
        connection.close()

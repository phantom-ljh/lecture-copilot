"""Translation operations on the same private capture DB and immutable ASR keys."""
import hashlib
from datetime import UTC, datetime

from lecture_copilot.capture.live import can_translate_open
from lecture_copilot.capture.transcripts import MAX_RESULT_BYTES as MAX_TRANSCRIPT_BYTES
from lecture_copilot.capture.translations import (
    MAX_TRANSLATION_STORAGE_BYTES,
    ChunkTranslation,
    TranslationIndex,
    TranslationStatus,
    eligibility,
)
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
)
from lecture_copilot.translation.models import MAX_RESULT_BYTES, TranslationResult
from lecture_copilot.translation.quality import review_numbers

# At most eight bounded ASR/translation BLOB pairs are held at a time.
PROGRESS_BATCH_SIZE = 8


class TranslationStore:
    def _translation(self, connection, transcript):
        if transcript is None:
            return None
        row = connection.execute(
            'SELECT created_at,source_sha256,result_sha256,'
            'CASE WHEN length(data) BETWEEN 1 AND ? THEN data ELSE NULL END,length(data) '
            'FROM capture_translations WHERE capture_id=? AND sequence=? AND language=?',
            (MAX_RESULT_BYTES, str(transcript.capture_id), transcript.sequence,
             transcript.requested_language),
        ).fetchone()
        return self._translation_row(transcript, row)

    @staticmethod
    def _translation_row(transcript, row):
        """Do not bypass source, size, checksum or semantic checks in batch reads."""
        if transcript is None:
            return None
        if row is None:
            return None
        try:
            if (not 0 < row[4] <= MAX_RESULT_BYTES or hashlib.sha256(row[3]).hexdigest() != row[2]
                    or row[1] != transcript.result_sha256 or eligibility(transcript) != 'pending'):
                raise ValueError('translation source/checksum')
            result = TranslationResult.model_validate_json(row[3])
            if (result.source_text != transcript.result.raw_text or result.numeric_review is None):
                raise ValueError('translation raw source/review')
            return ChunkTranslation(capture_id=transcript.capture_id, sequence=transcript.sequence,
                                    requested_language=transcript.requested_language,
                                    source_transcript_sha256=row[1], start_sample=transcript.start_sample,
                                    sample_count=transcript.sample_count, created_at=row[0],
                                    translation_sha256=row[2], result=result)
        except (TypeError, ValueError) as exc:
            raise SessionCorrupt from exc

    def translation(self, capture_id, sequence, language):
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                transcript = self._transcript(connection, capture_id, sequence, language)
                return self._translation(connection, transcript)
        finally:
            connection.close()

    def translation_index(self, capture_id, language):
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                capture = self._detail(connection, capture_id)
                return self._translation_index(connection, capture, language)
        finally:
            connection.close()

    def _translation_index(self, connection, capture, language):
        capture_id = capture.capture_id
        entries = []
        for start in range(0, capture.chunk_count, PROGRESS_BATCH_SIZE):
            end = min(start + PROGRESS_BATCH_SIZE, capture.chunk_count)
            rows = connection.execute(
                'SELECT t.sequence,t.created_at,'
                'CASE WHEN length(t.data) BETWEEN 1 AND ? THEN t.data ELSE NULL END,'
                't.result_sha256,length(t.data),m.created_at,m.source_sha256,m.result_sha256,'
                'CASE WHEN length(m.data) BETWEEN 1 AND ? THEN m.data ELSE NULL END,length(m.data) '
                'FROM capture_transcripts t LEFT JOIN capture_translations m '
                'ON m.capture_id=t.capture_id AND m.sequence=t.sequence AND m.language=t.language '
                'WHERE t.capture_id=? AND t.language=? AND t.sequence>=? AND t.sequence<? '
                'ORDER BY t.sequence LIMIT ?',
                (MAX_TRANSCRIPT_BYTES, MAX_RESULT_BYTES, str(capture_id), language,
                 start, end, PROGRESS_BATCH_SIZE),
            ).fetchall()
            indexed = {row[0]: row for row in rows}
            for chunk in capture.chunks[start:end]:
                row = indexed.get(chunk.sequence)
                transcript = self._transcript_row(capture, chunk.sequence, language,
                                                  row[1:5] if row else None)
                translated = self._translation_row(transcript,
                    row[5:] if row and row[9] is not None else None)
                entries.append(TranslationStatus(sequence=chunk.sequence,
                    state='completed' if translated else eligibility(transcript),
                    source_transcript_sha256=transcript.result_sha256 if transcript else None,
                    translation_sha256=translated.translation_sha256 if translated else None))
        return TranslationIndex(capture_id=capture_id, language=language,
                                chunk_count=capture.chunk_count, entries=entries)

    def save_translation(self, capture_id, sequence, language, source_sha256, result):
        result = TranslationResult.model_validate_json(result.model_dump_json())
        result.numeric_review = review_numbers(result.source_text, result.translated_text)
        data = result.model_dump_json().encode('utf-8')
        if len(data) > MAX_RESULT_BYTES:
            raise SessionQuota
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                capture = self._detail(connection, capture_id)
                if capture.state == 'open' and not can_translate_open(capture, sequence, language):
                    raise SessionConflict
                transcript = self._transcript(connection, capture_id, sequence, language, capture)
                if transcript is None:
                    raise SessionNotFound
                if transcript.result_sha256 != source_sha256:
                    raise SessionConflict
                if eligibility(transcript) != 'pending' or result.source_text != transcript.result.raw_text:
                    raise ValueError('translation source')
                saved = self._translation(connection, transcript)
                if saved:
                    return saved
                used = connection.execute('SELECT coalesce(sum(length(data)),0) FROM capture_translations').fetchone()[0]
                if used + len(data) > MAX_TRANSLATION_STORAGE_BYTES:
                    raise SessionQuota
                connection.execute('INSERT INTO capture_translations VALUES (?,?,?,?,?,?,?)',
                    (str(capture_id), sequence, language, datetime.now(UTC).isoformat(),
                     source_sha256, hashlib.sha256(data).hexdigest(), data))
                return self._translation(connection, transcript)
        finally:
            connection.close()

    def export_translations(self, capture_id, language, format):
        from lecture_copilot.capture.translation_export import BilingualExport
        if language not in ('en', 'zh', 'auto') or format not in ('json', 'txt'):
            raise ValueError('export options')
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                capture = self._detail(connection, capture_id)
                if capture.state == 'open':
                    raise SessionConflict
                export = BilingualExport(capture, language, format)
                for chunk in capture.chunks:
                    transcript = self._transcript(connection, capture_id, chunk.sequence, language, capture)
                    translated = self._translation(connection, transcript)
                    export.append(transcript, translated)
                return export.finish()
        finally:
            connection.close()

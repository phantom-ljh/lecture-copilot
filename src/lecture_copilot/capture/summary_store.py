import hashlib
import json
from datetime import UTC, datetime

from lecture_copilot.capture.summaries import (
    SavedSummary,
    SummaryIndex,
    SummaryStatus,
    build_input,
    verify_output,
    window_ends,
)
from lecture_copilot.sessions.repository import (
    SessionConflict,
    SessionCorrupt,
    SessionNotFound,
    SessionQuota,
)
from lecture_copilot.summaries.models import (
    MAX_RESULT_BYTES,
    WINDOW_CHUNKS,
    SummaryInput,
    SummaryOutput,
)

MAX_SUMMARY_STORAGE_BYTES = 64 * 1024 * 1024
MAX_EXPORT_BYTES = 32 * 1024 * 1024


class SummaryStore:
    def _summary_input(self, connection, capture, end_sequence, language):
        if end_sequence not in window_ends(capture.chunk_count, capture.state == 'open'):
            raise SessionNotFound
        first = end_sequence // WINDOW_CHUNKS * WINDOW_CHUNKS
        transcripts = [self._transcript(connection, capture.capture_id, sequence, language, capture)
                       for sequence in range(first, end_sequence + 1)]
        return build_input(capture, end_sequence, language, transcripts)

    def summary_input(self, capture_id, end_sequence, language):
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                return self._summary_input(connection, self._detail(connection, capture_id), end_sequence, language)
        finally:
            connection.close()

    def _summary(self, connection, source):
        row = connection.execute(
            'SELECT created_at,sha256,CASE WHEN length(data) BETWEEN 1 AND ? THEN data ELSE NULL END '
            'FROM capture_summaries WHERE capture_id=? AND end_sequence=? AND language=?',
            (MAX_RESULT_BYTES, str(source.capture_id), source.end_sequence, source.requested_language),
        ).fetchone()
        if row is None:
            return None
        try:
            if not isinstance(row[2], bytes) or hashlib.sha256(row[2]).hexdigest() != row[1]:
                raise ValueError('summary size/checksum')
            value = json.loads(row[2])
            if value.keys() != {'source', 'output'} or SummaryInput.model_validate(value['source']) != source:
                raise ValueError('summary source changed')
            output = SummaryOutput.model_validate(value['output'])
            verify_output(output, source)
            return SavedSummary(capture_id=source.capture_id, end_sequence=source.end_sequence,
                requested_language=source.requested_language, created_at=row[0], summary_sha256=row[1],
                source=source, output=output)
        except (ValueError, TypeError, AttributeError) as exc:
            raise SessionCorrupt from exc

    def summary(self, capture_id, end_sequence, language):
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                source = self._summary_input(connection, self._detail(connection, capture_id), end_sequence, language)
                return self._summary(connection, source)
        finally:
            connection.close()

    def _summary_entries(self, connection, capture, language):
        if capture.state == 'open' and capture.live_plan is not None and not capture.live_plan.summarize_chinese:
            if connection.execute('SELECT 1 FROM capture_summaries WHERE capture_id=? LIMIT 1',
                                  (str(capture.capture_id),)).fetchone():
                raise SessionCorrupt
            return
        for end in window_ends(capture.chunk_count, capture.state == 'open'):
            try:
                source = self._summary_input(connection, capture, end, language)
            except SessionConflict:
                if connection.execute('SELECT 1 FROM capture_summaries WHERE capture_id=? AND end_sequence=? AND language=?',
                                      (str(capture.capture_id), end, language)).fetchone():
                    raise SessionCorrupt
                yield SummaryStatus(end_sequence=end, state='missing_transcript'), None
                continue
            except ValueError:
                if connection.execute('SELECT 1 FROM capture_summaries WHERE capture_id=? AND end_sequence=? AND language=?',
                                      (str(capture.capture_id), end, language)).fetchone():
                    raise SessionCorrupt
                yield SummaryStatus(end_sequence=end, state='input_too_large'), None
                continue
            saved = self._summary(connection, source)
            yield SummaryStatus(end_sequence=end, state='completed' if saved else 'pending',
                input_sha256=source.sha256, summary_sha256=saved.summary_sha256 if saved else None), saved

    def summary_index(self, capture_id, language):
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                capture = self._detail(connection, capture_id)
                return SummaryIndex(capture_id=capture_id, language=language, chunk_count=capture.chunk_count,
                    entries=[entry for entry, _ in self._summary_entries(connection, capture, language)])
        finally:
            connection.close()

    def save_summary(self, capture_id, end_sequence, language, source, output):
        output = SummaryOutput.model_validate_json(output.model_dump_json())
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                current = self._summary_input(connection, self._detail(connection, capture_id), end_sequence, language)
                if current != source:
                    raise SessionConflict
                verify_output(output, current)
                saved = self._summary(connection, current)
                if saved:
                    return saved  # First committed generation stays unchanged across retries.
                data = json.dumps({'source': current.model_dump(mode='json'), 'output': output.model_dump(mode='json')},
                                  ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                used = connection.execute('SELECT coalesce(sum(length(data)),0) FROM capture_summaries').fetchone()[0]
                if len(data) > MAX_RESULT_BYTES or used + len(data) > MAX_SUMMARY_STORAGE_BYTES:
                    raise SessionQuota
                connection.execute('INSERT INTO capture_summaries VALUES (?,?,?,?,?,?)',
                    (str(capture_id), end_sequence, language, datetime.now(UTC).isoformat(),
                     hashlib.sha256(data).hexdigest(), data))
                return self._summary(connection, current)
        finally:
            connection.close()

    def export_summaries(self, capture_id, language):
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN')
                capture = self._detail(connection, capture_id)
                if capture.state == 'open':
                    raise SessionConflict
                # At most 60 windows, streamed into a bounded bytearray within one read snapshot.
                prefix = json.dumps({'schema_version': '1', 'kind': 'classroom_cited_summaries',
                    'capture': capture.model_dump(mode='json'), 'requested_language': language,
                    'warnings': ['asr_unverified', 'generated_claims_unverified', 'windowed_not_cumulative']},
                    ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                data = bytearray(prefix[:-1] + b',"entries":[')
                for index, (status, saved) in enumerate(self._summary_entries(connection, capture, language)):
                    block = json.dumps({'status': status.model_dump(mode='json'),
                        'summary': saved.model_dump(mode='json') if saved else None},
                        ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                    if len(data) + len(block) + 3 > MAX_EXPORT_BYTES:
                        raise SessionQuota
                    if index:
                        data.extend(b',')
                    data.extend(block)
                data.extend(b']}')
                return bytes(data)
        finally:
            connection.close()

import hashlib
import json

from lecture_copilot.capture.live import LivePlan, recipe_sha
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt

MAX_LIVE_PLAN_BYTES = 1024


class LiveStore:
    @staticmethod
    def _live_plan(connection, capture_id, hints, decoding_locked):
        row = connection.execute(
            'SELECT CASE WHEN length(data) BETWEEN 1 AND ? THEN data ELSE NULL END,sha256 '
            'FROM capture_live WHERE capture_id=?', (MAX_LIVE_PLAN_BYTES, str(capture_id)),
        ).fetchone()
        if row is None:
            return None
        try:
            if not isinstance(row[0], bytes) or hashlib.sha256(row[0]).hexdigest() != row[1]:
                raise ValueError('live plan checksum/size')
            value = json.loads(row[0])
            legacy_keys = {'policy', 'language', 'decoding_hints_sha256'}
            if not isinstance(value, dict) or set(value) not in (legacy_keys, legacy_keys | {'translate_chinese'},
                                                          legacy_keys | {'translate_chinese', 'summarize_chinese'}):
                raise ValueError('live plan schema')
            plan = LivePlan.model_validate(value)
            if (plan.decoding_hints_sha256 != (recipe_sha(hints) if plan.language == 'en' else None)
                    or (plan.language == 'en' and not decoding_locked)):
                raise ValueError('live decoding recipe changed')
            return plan
        except (ValueError, TypeError) as exc:
            raise SessionCorrupt from exc

    def start_live(self, capture_id, language, hints=None, *, translate_chinese=False, summarize_chinese=True):
        plan = LivePlan(language=language, decoding_hints_sha256=recipe_sha(hints), translate_chinese=translate_chinese,
                        summarize_chinese=summarize_chinese)
        if hints is not None and language != 'en':
            raise ValueError('English-only hints')
        connection = self._connect()
        try:
            with connection:
                connection.execute('BEGIN IMMEDIATE')
                saved = self._detail(connection, capture_id)
                if saved.live_plan is not None:
                    if saved.live_plan != plan:
                        raise SessionConflict
                    return saved
                if saved.state != 'open' or connection.execute(
                        'SELECT 1 FROM capture_transcripts WHERE capture_id=? LIMIT 1', (str(capture_id),)).fetchone():
                    raise SessionConflict
                if language == 'en':
                    existing, locked = self._decoding(connection, capture_id)
                    if locked:
                        if existing != hints:
                            raise SessionConflict
                    else:
                        self._insert_decoding(connection, capture_id, hints)
                data = plan.model_dump_json().encode()
                connection.execute('INSERT INTO capture_live VALUES (?,?,?)',
                    (str(capture_id), data, hashlib.sha256(data).hexdigest()))
                return self._detail(connection, capture_id)
        finally:
            connection.close()

"""Immutable English decoding choice, frozen before even a failed inference."""
import hashlib
import json

from lecture_copilot.asr.models import ASRDecodingHints
from lecture_copilot.capture.live import can_decode_open
from lecture_copilot.sessions.repository import SessionConflict, SessionCorrupt, SessionNotFound

MAX_RECIPE_BYTES = 16384


class DecodingStore:
    @staticmethod
    def _decoding(connection, capture_id):
        row = connection.execute(
            "SELECT CASE WHEN length(data) BETWEEN 1 AND ? THEN data ELSE NULL END,"
            "sha256,length(data) FROM capture_decoding WHERE capture_id=?",
            (MAX_RECIPE_BYTES, str(capture_id)),
        ).fetchone()
        if row is None:
            # Historical English receipts are an implicit immutable unprompted plan.
            prior, locked = DecodingStore._first_english_recipe(connection, capture_id)
            if prior is not None:
                raise SessionCorrupt
            return None, locked
        try:
            if (not isinstance(row[0], bytes) or not 0 < row[2] <= MAX_RECIPE_BYTES
                    or hashlib.sha256(row[0]).hexdigest() != row[1]):
                raise ValueError("decoding recipe checksum/size")
            value = json.loads(row[0])
            hints = ASRDecodingHints.model_validate(value) if value is not None else None
            prior, has_receipt = DecodingStore._first_english_recipe(connection, capture_id)
            if has_receipt and prior != (hints.model_dump(mode="json") if hints else None):
                raise ValueError("decoding recipe differs from committed English evidence")
            return hints, True
        except (ValueError, TypeError) as exc:
            raise SessionCorrupt from exc

    @staticmethod
    def _first_english_recipe(connection, capture_id):
        row = connection.execute(
            "SELECT CASE WHEN length(data) BETWEEN 1 AND 2097152 THEN data ELSE NULL END "
            "FROM capture_transcripts WHERE capture_id=? AND language='en' ORDER BY sequence LIMIT 1",
            (str(capture_id),),
        ).fetchone()
        if row is None:
            return None, False
        try:
            return json.loads(row[0]).get("decoding_hints"), True
        except (ValueError, TypeError, AttributeError) as exc:
            raise SessionCorrupt from exc

    @staticmethod
    def _insert_decoding(connection, capture_id, hints):
        data = hints.model_dump_json().encode("utf-8") if hints else b"null"
        if len(data) > MAX_RECIPE_BYTES:
            raise ValueError("decoding recipe exceeds storage budget")
        connection.execute("INSERT INTO capture_decoding VALUES (?,?,?)",
                           (str(capture_id), data, hashlib.sha256(data).hexdigest()))

    def bind_decoding(self, capture_id, hints):
        hints = ASRDecodingHints.model_validate_json(hints.model_dump_json())
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                saved = self._detail(connection, capture_id)
                if saved.state == "open" or not saved.chunk_count:
                    raise SessionConflict
                existing, locked = self._decoding(connection, capture_id)
                if locked:
                    if existing != hints:
                        raise SessionConflict
                    return saved  # Byte-identical recipe retries are safe after recognition.
                self._insert_decoding(connection, capture_id, hints)
                return self._detail(connection, capture_id)
        finally:
            connection.close()

    def begin_decoding(self, capture_id, sequence, language):
        connection = self._connect()
        try:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                saved = self._detail(connection, capture_id)
                if not 0 <= sequence < saved.chunk_count:
                    raise SessionNotFound
                if saved.state == "open" and not can_decode_open(saved, sequence, language):
                    raise SessionConflict
                # A default attempt pins null BEFORE releasing the lock for inference.
                # Bind-vs-recognize races therefore select one recipe, never mix chunks.
                if (language == "en" and not connection.execute(
                        "SELECT 1 FROM capture_decoding WHERE capture_id=?",
                        (str(capture_id),)).fetchone()):
                    self._insert_decoding(connection, capture_id, None)
                return saved
        finally:
            connection.close()

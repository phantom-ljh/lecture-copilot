"""Incremental ASR protocol and bounded session state, independent of any model.

Original implementation informed by sherpa-onnx's online recognizer lifecycle,
FunASR's per-stream caches and Whisper-Streaming's bounded hypothesis buffers.
Endpoints here are provisional source intervals, never archived word timestamps.
"""
import copy
import hashlib
import math
import re
import struct
import threading
import time
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

RATE = 16000
MAX_PACKET_SAMPLES = RATE
MIN_PACKET_SAMPLES = 1600
MAX_STREAM_SAMPLES = RATE * 7200
MAX_PACKETS = 72001
MAX_UTTERANCE_SAMPLES = RATE * 20
ZERO_CHAIN = '0' * 64
HASH = re.compile(r'^[0-9a-f]{64}$')


class OnlineConflict(Exception):
    """Missing stream, changed retry, gap, stale acknowledgement or closed input."""


class OnlineBusy(Exception):
    pass


class OnlineFailed(Exception):
    pass


class OnlineUnavailable(Exception):
    pass


class OnlineTimeout(Exception):
    pass


class Decoder(Protocol):
    def step(self, pcm: bytes) -> tuple[str, bool]: ...
    def finish(self) -> tuple[str, int]: ...
    def close(self) -> None: ...


class OnlineEngine(Protocol):
    manifest_sha256: str
    def create(self) -> Decoder: ...


@dataclass(frozen=True)
class Packet:
    session: str
    sequence: int
    start_sample: int
    pcm: bytes
    previous_chain_sha256: str = ZERO_CHAIN
    finish: bool = False

    @property
    def samples(self):
        return len(self.pcm) // 2

    @property
    def sha256(self):
        return hashlib.sha256(self.pcm).hexdigest()

    def validate(self):
        if (type(self.session) is not str or str(UUID(self.session)) != self.session
                or type(self.sequence) is not int or not 0 <= self.sequence < MAX_PACKETS
                or type(self.start_sample) is not int or not 0 <= self.start_sample <= MAX_STREAM_SAMPLES
                or type(self.pcm) is not bytes or len(self.pcm) % 2
                or type(self.finish) is not bool
                or not (0 <= self.samples <= MAX_PACKET_SAMPLES if self.finish
                        else MIN_PACKET_SAMPLES <= self.samples <= MAX_PACKET_SAMPLES)
                or self.start_sample + self.samples > MAX_STREAM_SAMPLES
                or type(self.previous_chain_sha256) is not str
                or not HASH.fullmatch(self.previous_chain_sha256)):
            raise ValueError('invalid bounded 16 kHz mono signed PCM packet')
        return self

    def identity(self):
        return (self.sequence, self.start_sample, self.sha256, self.finish,
                self.previous_chain_sha256)


def chain_sha256(packet, model_sha256):
    return hashlib.sha256(b'lecture-online-chain-v1\0' + UUID(packet.session).bytes
        + bytes.fromhex(model_sha256) + bytes.fromhex(packet.previous_chain_sha256)
        + struct.pack('>QQI?', packet.sequence, packet.start_sample, packet.samples, packet.finish)
        + bytes.fromhex(packet.sha256)).hexdigest()


def checked_text(text):
    if type(text) is not str or len(text) > 8192 or len(text.encode('utf-8')) > 16384:
        raise ValueError('online hypothesis exceeds bounded UTF-8 text contract')
    return text


@dataclass
class Stream:
    received: float
    total: int = 0
    sequence: int = 0
    chain: str = ZERO_CHAIN
    utterance_start: int = 0
    decoder: Decoder | None = None
    partial: str = ''
    last_key: tuple | None = None
    last_receipt: dict | None = None
    closed: bool = False


class OnlineSessions:
    """One serial model lane, bounded independent decoder caches and one retry receipt.

    There is no raw PCM history, global transcript history or silent eviction of
    active streams. An expired/failed stream requires an explicit fresh UUID and
    sequence zero; callers keep the durable audio on the existing capture path.
    """
    def __init__(self, engine: OnlineEngine, *, max_sessions=4, ttl_seconds=30, clock=time.monotonic):
        if (type(max_sessions) is not int or not 1 <= max_sessions <= 8
                or type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 60
                or type(engine.manifest_sha256) is not str or not HASH.fullmatch(engine.manifest_sha256)):
            raise ValueError('bounded online session settings required')
        self.engine, self.max_sessions, self.ttl, self.clock = engine, max_sessions, ttl_seconds, clock
        self.streams = {}
        self._slot = threading.Lock()

    def _drop(self, key):
        state = self.streams.pop(key)
        if state.decoder is not None:
            decoder = state.decoder
            state.decoder = None
            decoder.close()

    def accept(self, packet: Packet):
        packet.validate()
        if not self._slot.acquire(blocking=False):
            raise OnlineBusy()
        try:
            return self._accept(packet)
        finally:
            self._slot.release()

    def _accept(self, packet):
        now = self.clock()
        self._expire(now)
        state = self.streams.get(packet.session)
        if state is None:
            if packet.sequence != 0 or packet.start_sample != 0 or packet.previous_chain_sha256 != ZERO_CHAIN:
                raise OnlineConflict()
            if len(self.streams) >= self.max_sessions:
                raise OnlineBusy()
            state = self.streams[packet.session] = Stream(now)
        return self._advance(packet, state, now)

    def _expire(self, now):
        count = 0
        for key, state in list(self.streams.items()):
            if now - state.received >= self.ttl:
                self._drop(key)
                count += 1
        return count

    def expire_idle(self):
        if not self._slot.acquire(blocking=False):
            return 0
        try:
            return self._expire(self.clock())
        finally:
            self._slot.release()

    def _advance(self, packet, state, now):
        key = packet.identity()
        if key == state.last_key:
            state.received = now
            receipt = copy.deepcopy(state.last_receipt)
            receipt.update(replayed=True, native_work_seconds=None)
            return receipt
        if (state.closed or packet.sequence != state.sequence or packet.start_sample != state.total
                or packet.previous_chain_sha256 != state.chain):
            raise OnlineConflict()
        started = self.clock()
        endpoints = []
        try:
            position = packet.start_sample
            while position < packet.start_sample + packet.samples:
                if state.decoder is None:
                    state.decoder = self.engine.create()
                count = min(packet.start_sample + packet.samples - position,
                            MAX_UTTERANCE_SAMPLES - (position - state.utterance_start))
                left = (position - packet.start_sample) * 2
                text, endpoint = state.decoder.step(packet.pcm[left:left + 2 * count])
                state.partial = checked_text(text)
                if type(endpoint) is not bool:
                    raise ValueError('invalid online endpoint')
                position += count
                if position - state.utterance_start == MAX_UTTERANCE_SAMPLES:
                    self._finalize(state, position, 'audio_budget', endpoints, flush=True)
                elif endpoint:
                    self._finalize(state, position, 'native_endpoint', endpoints, flush=False)
            if packet.finish:
                if state.decoder is not None:
                    self._finalize(state, position, 'input_finished', endpoints, flush=True)
                state.closed = True
            chain = chain_sha256(packet, self.engine.manifest_sha256)
            receipt = {'scope': 'experimental-online-asr-v1', 'stable': False, 'language': 'en',
                'session': packet.session, 'sequence': packet.sequence, 'start_sample': packet.start_sample,
                'sample_count': packet.samples, 'accepted_samples': position,
                'input_sha256': packet.sha256, 'source_chain_sha256': chain,
                'model_manifest_sha256': self.engine.manifest_sha256,
                'partial_text': state.partial, 'endpoints': endpoints,
                'interval_policy': 'input-packet-or-budget-boundary-v1',
                'closed': state.closed, 'replayed': False,
                'native_work_seconds': self.clock() - started}
            validate_receipt(receipt, packet, self.engine.manifest_sha256)
            state.received = self.clock()
            state.total, state.sequence, state.chain = position, packet.sequence + 1, chain
            state.last_key, state.last_receipt = key, copy.deepcopy(receipt)
            return receipt
        except Exception as error:
            self._drop(packet.session)
            raise OnlineFailed('online decoder state discarded') from error

    @staticmethod
    def _finalize(state, end, reason, endpoints, *, flush):
        padding = 0
        if flush:
            text, padding = state.decoder.finish()
            state.partial = checked_text(text)
        if type(padding) is not int or not 0 <= padding <= RATE:
            raise ValueError('invalid decoder-only padding receipt')
        endpoints.append({'text': state.partial, 'start_sample': state.utterance_start,
                          'end_sample': end, 'reason': reason, 'decoder_padding_samples': padding})
        state.decoder.close()
        state.decoder = None
        state.utterance_start, state.partial = end, ''

    def close(self):
        with self._slot:
            failed = False
            for key in list(self.streams):
                try:
                    self._drop(key)
                except Exception:  # noqa: BLE001 - release every decoder even if native cleanup fails.
                    failed = True
            if failed:
                raise OnlineFailed('online decoder cleanup failed')


def validate_receipt(value, packet, model_sha256):
    """Validate worker boundary without loading ASR, web, NumPy or Pydantic."""
    expected = {'scope': 'experimental-online-asr-v1', 'stable': False, 'language': 'en',
        'session': packet.session, 'sequence': packet.sequence, 'start_sample': packet.start_sample,
        'sample_count': packet.samples, 'accepted_samples': packet.start_sample + packet.samples,
        'input_sha256': packet.sha256, 'source_chain_sha256': chain_sha256(packet, model_sha256),
        'model_manifest_sha256': model_sha256, 'closed': packet.finish,
        'interval_policy': 'input-packet-or-budget-boundary-v1'}
    if type(value) is not dict or any(type(value.get(k)) is not type(v) or value[k] != v for k, v in expected.items()):
        raise ValueError('online worker source mismatch')
    if set(value) != set(expected) | {'partial_text', 'endpoints', 'replayed', 'native_work_seconds'}:
        raise ValueError('unexpected online receipt fields')
    checked_text(value['partial_text'])
    if value['closed'] and value['partial_text']:
        raise ValueError('closed stream has a pending hypothesis')
    replayed, elapsed = value['replayed'], value['native_work_seconds']
    if type(replayed) is not bool or (elapsed is not None if replayed else
            type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0):
        raise ValueError('invalid online timing')
    if type(value['endpoints']) is not list or len(value['endpoints']) > 2:
        raise ValueError('invalid endpoint count')
    last = None
    for endpoint in value['endpoints']:
        if (type(endpoint) is not dict or set(endpoint) != {'text', 'start_sample', 'end_sample', 'reason', 'decoder_padding_samples'}
                or type(endpoint['start_sample']) is not int or type(endpoint['end_sample']) is not int
                or not 0 <= endpoint['start_sample'] < endpoint['end_sample'] <= value['accepted_samples']
                or endpoint['end_sample'] < packet.start_sample
                or endpoint['end_sample'] - endpoint['start_sample'] > MAX_UTTERANCE_SAMPLES
                or last is not None and endpoint['start_sample'] != last
                or endpoint['reason'] not in ('audio_budget', 'native_endpoint', 'input_finished')
                or type(endpoint['decoder_padding_samples']) is not int
                or not 0 <= endpoint['decoder_padding_samples'] <= RATE):
            raise ValueError('invalid source interval endpoint')
        if (endpoint['reason'] == 'input_finished' and not packet.finish
                or endpoint['reason'] == 'audio_budget'
                    and endpoint['end_sample'] - endpoint['start_sample'] != MAX_UTTERANCE_SAMPLES
                or endpoint['reason'] == 'native_endpoint' and endpoint['decoder_padding_samples'] != 0):
            raise ValueError('endpoint policy does not match its receipt')
        checked_text(endpoint['text'])
        last = endpoint['end_sample']
    if packet.finish and packet.samples and last != value['accepted_samples']:
        raise ValueError('final packet must finalize its complete audio prefix')
    return value

"""Killable warm online-ASR worker; session state never survives a worker failure."""
import json
import multiprocessing
import os
import threading
from multiprocessing.shared_memory import SharedMemory
from pathlib import Path
from uuid import uuid4

from lecture_copilot.asr.online import (
    HASH,
    OnlineBusy,
    OnlineConflict,
    OnlineFailed,
    OnlineSessions,
    OnlineTimeout,
    OnlineUnavailable,
    Packet,
    validate_receipt,
)

MAX_MESSAGE_BYTES = 65536
INPUT_BYTES = 32000
CONTROL_BYTES = 2048
ERRORS = {'busy': OnlineBusy, 'conflict': OnlineConflict, 'failed': OnlineFailed,
          'unavailable': OnlineUnavailable, 'invalid': ValueError}


def serve_online(connection, manifest_path, manifest_sha256, shared_name, engine_factory=None):
    """Only native model state and bounded sessions remain between pipe requests."""
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['ORT_DISABLE_TELEMETRY'] = '1'
    with open(os.devnull, 'w') as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    manager = None
    memory = None
    try:
        memory = SharedMemory(name=shared_name)
        while True:
            if not connection.poll(1):
                if manager is not None:
                    manager.expire_idle()
                continue
            job = json.loads(connection.recv_bytes(CONTROL_BYTES))
            request_id = job.pop('request_id')
            retire = False
            try:
                count = job.pop('pcm_bytes')
                if type(count) is not int or not 0 <= count <= INPUT_BYTES:
                    raise ValueError('invalid shared PCM size')
                pcm = bytes(memory.buf[:count])
                packet = Packet(pcm=pcm, **job).validate()
                if manager is None:
                    if engine_factory is None:
                        from lecture_copilot.asr.sherpa_online import SherpaOnlineEngine
                        engine_factory = SherpaOnlineEngine
                    manager = OnlineSessions(engine_factory(manifest_path, manifest_sha256))
                reply = {'request_id': request_id, 'result': manager.accept(packet)}
            except OnlineConflict:
                reply = {'request_id': request_id, 'error': 'conflict'}
            except OnlineBusy:
                reply = {'request_id': request_id, 'error': 'busy'}
            except OnlineUnavailable:
                reply = {'request_id': request_id, 'error': 'unavailable'}
                retire = True
            except (ValueError, TypeError, KeyError):
                reply = {'request_id': request_id, 'error': 'invalid'}
            except Exception:  # noqa: BLE001 - native errors must not expose spoken text.
                reply = {'request_id': request_id, 'error': 'failed'}
                retire = True
            encoded = json.dumps(reply, ensure_ascii=False, allow_nan=False).encode('utf-8')
            if len(encoded) > MAX_MESSAGE_BYTES:
                encoded = json.dumps({'request_id': request_id, 'error': 'failed'}).encode()
                retire = True
            memory.buf[INPUT_BYTES:INPUT_BYTES + len(encoded)] = encoded
            connection.send_bytes(json.dumps({'request_id': request_id, 'length': len(encoded)}).encode())
            # Release current PCM and response references before idling.
            job = reply = encoded = pcm = packet = None
            if retire:
                return
    except (EOFError, OSError, ValueError, KeyError, TypeError):
        return
    finally:
        try:
            if manager is not None:
                manager.close()
        finally:
            try:
                if memory is not None:
                    memory.close()
            finally:
                connection.close()


class OnlineProcess:
    def __init__(self, manifest_path: Path, manifest_sha256: str, *, timeout_seconds=15,
                 worker_target=serve_online):
        if (type(manifest_sha256) is not str or not HASH.fullmatch(manifest_sha256)
                or type(timeout_seconds) not in (int, float) or not .05 <= timeout_seconds <= 30):
            raise ValueError('pinned manifest and bounded native deadline required')
        self.path, self.sha, self.timeout = Path(manifest_path), manifest_sha256, timeout_seconds
        self.target = worker_target
        self._context = multiprocessing.get_context('spawn')
        self._process = self._connection = self._memory = None
        self._slot = threading.Lock()
        self._closed = False

    def _discard(self, *, graceful=False):
        process, connection, memory = self._process, self._connection, self._memory
        self._process = self._connection = self._memory = None
        if connection is not None:
            connection.close()
        if process is not None:
            process.join(timeout=1 if graceful else .1)
            if process.is_alive():
                process.terminate()
                process.join(timeout=1)
            if process.is_alive():
                process.kill()
                process.join(timeout=3)
            if process.is_alive():
                self._process = process
                self._memory = memory
                raise OnlineFailed('online worker could not be reaped')
            process.close()
        if memory is not None:
            try:
                memory.close()
                try:
                    memory.unlink()
                except FileNotFoundError:
                    pass
            except (OSError, BufferError) as error:
                self._memory = memory
                raise OnlineFailed('online shared memory could not be released') from error

    def _start(self):
        if self._process is not None and self._process.is_alive():
            if self._connection is None:
                raise OnlineFailed('online worker is unavailable')
            return
        self._discard()
        parent = child = memory = process = None
        try:
            parent, child = self._context.Pipe()
            memory = SharedMemory(create=True, size=INPUT_BYTES + MAX_MESSAGE_BYTES)
            process = self._context.Process(target=self.target,
                args=(child, self.path, self.sha, memory.name), daemon=True, name='lecture-online-asr')
            process.start()
        except (OSError, RuntimeError, TypeError, AttributeError) as error:
            if parent is not None:
                parent.close()
            if process is not None:
                process.close()
            if memory is not None:
                memory.close()
                memory.unlink()
            raise OnlineFailed('online worker could not start') from error
        finally:
            if child is not None:
                child.close()
        self._process, self._connection, self._memory = process, parent, memory

    def accept(self, packet: Packet):
        packet.validate()
        if not self._slot.acquire(blocking=False):
            raise OnlineBusy()
        try:
            if self._closed:
                raise OnlineUnavailable('online service closed')
            self._start()
            request_id = str(uuid4())
            job = {'request_id': request_id, 'session': packet.session, 'sequence': packet.sequence,
                'start_sample': packet.start_sample, 'previous_chain_sha256': packet.previous_chain_sha256,
                'finish': packet.finish, 'pcm_bytes': len(packet.pcm)}
            try:
                self._memory.buf[:len(packet.pcm)] = packet.pcm
                self._connection.send_bytes(json.dumps(job).encode())
                if not self._connection.poll(self.timeout):
                    raise OnlineTimeout('online recognition exceeded deadline')
                ack = json.loads(self._connection.recv_bytes(CONTROL_BYTES))
                if (type(ack) is not dict or set(ack) != {'request_id', 'length'}
                        or ack['request_id'] != request_id or type(ack['length']) is not int
                        or not 0 < ack['length'] <= MAX_MESSAGE_BYTES):
                    raise OnlineFailed('online worker acknowledgement mismatch')
                reply = json.loads(bytes(self._memory.buf[INPUT_BYTES:INPUT_BYTES + ack['length']]))
                if type(reply) is not dict or reply.get('request_id') != request_id:
                    raise OnlineFailed('online worker acknowledgement mismatch')
                if 'error' in reply:
                    if set(reply) != {'request_id', 'error'} or reply['error'] not in ERRORS:
                        raise OnlineFailed('invalid online worker failure')
                    raise ERRORS[reply['error']]('online request could not be processed')
                if set(reply) != {'request_id', 'result'}:
                    raise OnlineFailed('invalid online worker response')
                try:
                    return validate_receipt(reply['result'], packet, self.sha)
                except (ValueError, TypeError, KeyError, AttributeError) as error:
                    raise OnlineFailed('invalid online worker source receipt') from error
            except (EOFError, OSError, json.JSONDecodeError, UnicodeError) as error:
                raise OnlineFailed('online worker disconnected') from error
            except (OnlineFailed, OnlineTimeout, OnlineUnavailable):
                self._discard()
                raise
        except OnlineFailed:
            self._discard()
            raise
        finally:
            self._slot.release()

    def close(self):
        with self._slot:
            self._closed = True
            self._discard(graceful=True)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

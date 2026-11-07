import json
import os
import time
import unittest
from dataclasses import replace
from functools import partial
from multiprocessing.shared_memory import SharedMemory
from uuid import uuid4

from test_online_core import FakeEngine

from lecture_copilot.asr.online import (
    OnlineBusy,
    OnlineConflict,
    OnlineFailed,
    OnlineSessions,
    OnlineTimeout,
    OnlineUnavailable,
    Packet,
)
from lecture_copilot.asr.online_service import INPUT_BYTES, OnlineProcess, serve_online


def slow_worker(connection, *_):
    connection.recv_bytes(65536)
    time.sleep(30)


def unread_worker(connection, *_):
    # A large pipe payload would block the parent before its response deadline.
    time.sleep(30)


def crash_worker(connection, *_):
    connection.recv_bytes(65536)
    os._exit(2)


def invalid_worker(connection, *_):
    connection.recv_bytes(65536)
    connection.send_bytes(b'\xff')
    time.sleep(30)


def wrong_ack_worker(connection, *_):
    job = json.loads(connection.recv_bytes(65536))
    connection.send_bytes(json.dumps({'request_id': 'not-' + job['request_id'], 'error': 'conflict'}).encode())
    time.sleep(30)


def forged_shared_worker(connection, _path, sha, name):
    memory = SharedMemory(name=name)
    job = json.loads(connection.recv_bytes(2048))
    request_id = job.pop('request_id')
    count = job.pop('pcm_bytes')
    packet = Packet(pcm=bytes(memory.buf[:count]), **job)
    receipt = OnlineSessions(FakeEngine(sha=sha)).accept(packet)
    receipt['input_sha256'] = 'f' * 64
    data = json.dumps({'request_id': request_id, 'result': receipt}).encode()
    memory.buf[INPUT_BYTES:INPUT_BYTES + len(data)] = data
    connection.send_bytes(json.dumps({'request_id': request_id, 'length': len(data)}).encode())
    time.sleep(30)


class OnlineProcessTests(unittest.TestCase):
    def setUp(self):
        self.service = OnlineProcess('synthetic-not-model-assets.json', 'a' * 64,
            timeout_seconds=3, worker_target=partial(serve_online, engine_factory=FakeEngine))
        self.packet = Packet(str(uuid4()), 0, 0, b'\0\0' * 1600)

    def tearDown(self): self.service.close()

    def test_warm_worker_keeps_incremental_state_and_exact_retry_receipt(self):
        first = self.service.accept(self.packet)
        pid = self.service._process.pid
        cached = self.service.accept(self.packet)
        self.assertEqual(cached['partial_text'], '1600')
        self.assertTrue(cached['replayed'])
        self.assertIsNone(cached['native_work_seconds'])
        second = self.service.accept(replace(self.packet, sequence=1, start_sample=1600,
                                    previous_chain_sha256=first['source_chain_sha256']))
        self.assertEqual(second['partial_text'], '3200')
        self.assertEqual(self.service._process.pid, pid)

    def test_conflict_does_not_restart_valid_decoder_or_destroy_retry(self):
        first = self.service.accept(self.packet)
        pid = self.service._process.pid
        with self.assertRaises(OnlineConflict):
            self.service.accept(replace(self.packet, sequence=1, start_sample=1600))
        self.assertEqual(self.service._process.pid, pid)
        self.assertEqual(self.service.accept(self.packet)['input_sha256'], first['input_sha256'])

    def test_worker_loss_requires_explicit_restart_of_nonzero_prefix(self):
        first = self.service.accept(self.packet)
        self.service._process.terminate(); self.service._process.join(timeout=2)
        with self.assertRaises(OnlineConflict):
            self.service.accept(replace(self.packet, sequence=1, start_sample=1600,
                                       previous_chain_sha256=first['source_chain_sha256']))

    def test_native_deadline_kills_and_reaps_worker(self):
        self.service.target = slow_worker; self.service.timeout = .1
        started = time.monotonic()
        with self.assertRaises(OnlineTimeout): self.service.accept(self.packet)
        self.assertLess(time.monotonic() - started, 4)
        self.assertIsNone(self.service._process)
        self.assertIsNone(self.service._connection)
        self.assertIsNone(self.service._memory)

    def test_unread_input_cannot_block_large_packet_send_beyond_deadline(self):
        self.service.target = unread_worker; self.service.timeout = .1
        started = time.monotonic()
        with self.assertRaises(OnlineTimeout):
            self.service.accept(replace(self.packet, pcm=b'\0\0' * 16000))
        self.assertLess(time.monotonic() - started, 4)
        self.assertIsNone(self.service._memory)

    def test_crash_invalid_encoding_and_wrong_ack_fail_without_private_errors(self):
        for worker in (crash_worker, invalid_worker, wrong_ack_worker):
            self.service.target = worker
            with self.subTest(worker=worker.__name__), self.assertRaises(OnlineFailed):
                self.service.accept(self.packet)
            self.assertIsNone(self.service._process)

    def test_shared_payload_source_is_revalidated_after_a_correct_ack(self):
        self.service.target = forged_shared_worker
        with self.assertRaises(OnlineFailed): self.service.accept(self.packet)
        self.assertIsNone(self.service._process)
        self.assertIsNone(self.service._memory)

    def test_busy_request_does_not_queue_or_start_a_worker(self):
        self.service._slot.acquire()
        try:
            with self.assertRaises(OnlineBusy): self.service.accept(self.packet)
            self.assertIsNone(self.service._process)
        finally: self.service._slot.release()

    def test_close_releases_worker_and_forbids_restart(self):
        self.service.accept(self.packet)
        name = self.service._memory.name
        self.service.close()
        with self.assertRaises(OnlineUnavailable): self.service.accept(self.packet)
        self.assertIsNone(self.service._process)
        self.assertIsNone(self.service._memory)
        with self.assertRaises(FileNotFoundError): SharedMemory(name=name)


if __name__ == '__main__': unittest.main()

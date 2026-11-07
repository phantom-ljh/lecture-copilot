"""Model-free protocol tests, runnable with the Python standard library alone."""
import copy
import unittest
from dataclasses import replace
from uuid import uuid4

from lecture_copilot.asr.online import (
    MAX_STREAM_SAMPLES,
    MAX_UTTERANCE_SAMPLES,
    ZERO_CHAIN,
    OnlineBusy,
    OnlineConflict,
    OnlineFailed,
    OnlineSessions,
    Packet,
    validate_receipt,
)


class FakeDecoder:
    def __init__(self, engine):
        self.engine, self.samples, self.closed = engine, 0, False
        self.received = bytearray()

    def step(self, pcm):
        self.received.extend(pcm)
        self.samples += len(pcm) // 2
        self.engine.total_samples += len(pcm) // 2
        return str(self.samples), self.engine.endpoint

    def finish(self):
        self.engine.flushes += 1
        return 'final:' + str(self.samples), 0

    def close(self):
        self.closed = True


class FakeEngine:
    def __init__(self, path=None, sha='a' * 64):
        self.manifest_sha256 = sha
        self.instances, self.flushes, self.total_samples = [], 0, 0
        self.endpoint = False

    def create(self):
        decoder = FakeDecoder(self)
        self.instances.append(decoder)
        return decoder


class OnlineCoreTests(unittest.TestCase):
    def setUp(self):
        self.engine = FakeEngine()
        self.now = 0
        self.manager = OnlineSessions(self.engine, clock=lambda: self.now)
        self.session = str(uuid4())

    def tearDown(self):
        self.manager.close()

    def packet(self, sequence=0, start=0, count=1600, previous=ZERO_CHAIN, finish=False):
        return Packet(self.session, sequence, start, b'\1\0' * count, previous, finish)

    def test_incremental_samples_use_same_decoder_without_prefix_replay(self):
        first = self.manager.accept(self.packet())
        second = self.manager.accept(self.packet(1, 1600, previous=first['source_chain_sha256']))
        self.assertEqual(second['partial_text'], '3200')
        self.assertEqual(len(self.engine.instances), 1)
        self.assertEqual(self.engine.total_samples, 3200)
        self.assertEqual(second['accepted_samples'], 3200)
        self.assertNotEqual(first['source_chain_sha256'], second['source_chain_sha256'])

    def test_exact_retry_is_source_bound_and_does_not_feed_or_decode_again(self):
        packet = self.packet()
        first = self.manager.accept(packet)
        second = self.manager.accept(packet)
        self.assertTrue(second.pop('replayed'))
        self.assertIsNone(second.pop('native_work_seconds'))
        first.pop('replayed'); first.pop('native_work_seconds')
        self.assertEqual(first, second)
        self.assertEqual(self.engine.total_samples, 1600)

    def test_returned_receipt_mutation_does_not_poison_retry(self):
        packet = self.packet()
        self.manager.accept(packet)['partial_text'] = 'invented'
        self.assertEqual(self.manager.accept(packet)['partial_text'], '1600')

    def test_changed_retries_gaps_old_ack_and_reordering_do_not_advance_state(self):
        packet = self.packet()
        first = self.manager.accept(packet)
        for changed in [replace(packet, pcm=b'\2\0' * 1600), replace(packet, finish=True),
                self.packet(1, 3200, previous=first['source_chain_sha256']), self.packet(1, 1600),
                self.packet(2, 1600, previous=first['source_chain_sha256'])]:
            with self.subTest(changed=changed.identity()), self.assertRaises(OnlineConflict):
                self.manager.accept(changed)
        self.assertEqual(self.engine.total_samples, 1600)
        self.assertEqual(self.manager.accept(packet)['partial_text'], '1600')

    def test_unknown_nonzero_prefix_cannot_silently_start_a_new_stream(self):
        with self.assertRaises(OnlineConflict):
            self.manager.accept(self.packet(1, 1600))
        self.assertFalse(self.manager.streams)

    def test_independent_sessions_do_not_share_audio_or_hypotheses(self):
        first = self.manager.accept(self.packet(count=3200))
        other = replace(self.packet(), session=str(uuid4()))
        second = self.manager.accept(other)
        self.assertEqual(second['partial_text'], '1600')
        self.assertNotEqual(first['source_chain_sha256'], second['source_chain_sha256'])
        self.assertEqual(len(self.engine.instances), 2)

    def test_session_capacity_rejects_without_evicting_existing_active_streams(self):
        for _ in range(4):
            self.manager.accept(replace(self.packet(), session=str(uuid4())))
        with self.assertRaises(OnlineBusy):
            self.manager.accept(self.packet())
        self.assertEqual(len(self.manager.streams), 4)

    def test_expiration_discards_decoder_and_requires_explicit_restart(self):
        first = self.manager.accept(self.packet())
        self.now = 30
        with self.assertRaises(OnlineConflict):
            self.manager.accept(self.packet(1, 1600, previous=first['source_chain_sha256']))
        self.assertTrue(self.engine.instances[0].closed)
        self.assertFalse(self.manager.streams)

    def test_idle_sweep_releases_hypotheses_without_waiting_for_another_packet(self):
        self.manager.accept(self.packet())
        self.now = 29
        self.assertEqual(self.manager.expire_idle(), 0)
        self.now = 30
        self.assertEqual(self.manager.expire_idle(), 1)
        self.assertTrue(self.engine.instances[0].closed)
        self.assertFalse(self.manager.streams)

    def test_empty_finish_flushes_once_and_closed_retry_is_idempotent(self):
        first = self.manager.accept(self.packet())
        final = self.packet(1, 1600, 0, first['source_chain_sha256'], True)
        result = self.manager.accept(final)
        self.assertTrue(result['closed'])
        self.assertEqual(result['partial_text'], '')
        self.assertEqual(result['endpoints'][0]['text'], 'final:1600')
        self.assertEqual(result['endpoints'][0]['end_sample'], 1600)
        self.assertTrue(self.manager.accept(final)['replayed'])
        self.assertEqual(self.engine.flushes, 1)
        with self.assertRaises(OnlineConflict):
            self.manager.accept(self.packet(2, 1600, previous=result['source_chain_sha256']))

    def test_zero_audio_finish_has_no_synthetic_speech_job(self):
        result = self.manager.accept(self.packet(count=0, finish=True))
        self.assertTrue(result['closed'])
        self.assertEqual(result['endpoints'], [])
        self.assertFalse(self.engine.instances)

    def test_natural_endpoint_preserves_source_interval_and_releases_decoder(self):
        self.engine.endpoint = True
        first = self.manager.accept(self.packet())
        self.assertEqual(first['endpoints'][0], {'text': '1600', 'start_sample': 0,
            'end_sample': 1600, 'reason': 'native_endpoint', 'decoder_padding_samples': 0})
        self.assertTrue(self.engine.instances[0].closed)
        self.assertEqual(self.engine.flushes, 0)
        self.manager.accept(self.packet(1, 1600, previous=first['source_chain_sha256']))
        self.assertEqual(len(self.engine.instances), 2)

    def test_audio_budget_splits_packet_without_loss_and_finishes_remainder(self):
        chain, start = ZERO_CHAIN, 0
        for sequence in range(19):
            result = self.manager.accept(self.packet(sequence, start, 16000, chain))
            chain, start = result['source_chain_sha256'], result['accepted_samples']
        result = self.manager.accept(self.packet(19, start, 12000, chain))
        result = self.manager.accept(self.packet(20, result['accepted_samples'], 16000,
                                                result['source_chain_sha256'], True))
        self.assertEqual([e['reason'] for e in result['endpoints']], ['audio_budget', 'input_finished'])
        self.assertEqual(result['endpoints'][0]['end_sample'], MAX_UTTERANCE_SAMPLES)
        self.assertEqual(result['endpoints'][1]['start_sample'], MAX_UTTERANCE_SAMPLES)
        self.assertEqual(self.engine.total_samples, 332000)
        self.assertEqual(b''.join(bytes(d.received) for d in self.engine.instances), b'\1\0' * 332000)
        self.assertTrue(all(d.closed for d in self.engine.instances))

    def test_packet_types_sizes_and_duration_limit_are_checked(self):
        packet = self.packet()
        damaged = [replace(packet, sequence=True), replace(packet, start_sample=True),
            replace(packet, pcm=b'\0'), replace(packet, pcm=b'\0\0' * 16001),
            replace(packet, pcm=b''), replace(packet, pcm=b'\0\0' * 1599),
            replace(packet, finish=1), replace(packet, previous_chain_sha256='X' * 64),
            replace(packet, session='not-a-uuid'), replace(packet, start_sample=MAX_STREAM_SAMPLES)]
        for value in damaged:
            with (self.subTest(packet=value.identity() if value.session == self.session else 'uuid'),
                  self.assertRaises(ValueError)):
                self.manager.accept(value)
        self.assertEqual(self.engine.total_samples, 0)

    def test_worker_receipt_rejects_unbound_source_invented_timing_and_intervals(self):
        packet = self.packet(finish=True)
        good = self.manager.accept(packet)
        damages = [('input_sha256', 'f' * 64), ('source_chain_sha256', 'f' * 64),
            ('accepted_samples', 0), ('stable', True), ('sequence', False),
            ('native_work_seconds', float('nan')), ('replayed', True), ('closed', False),
            ('partial_text', 'invented pending'), ('partial_text', '\ud800'),
            ('endpoints', [{'text': 'x', 'start_sample': -1, 'end_sample': 1,
                            'reason': 'input_finished', 'decoder_padding_samples': 0}])]
        for key, value in damages:
            bad = copy.deepcopy(good); bad[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_receipt(bad, packet, self.engine.manifest_sha256)

    def test_bad_backend_output_poisons_only_affected_stream(self):
        first = self.manager.accept(self.packet())
        self.engine.instances[0].step = lambda _: ('x' * 8193, False)
        with self.assertRaises(OnlineFailed):
            self.manager.accept(self.packet(1, 1600, previous=first['source_chain_sha256']))
        self.assertNotIn(self.session, self.manager.streams)
        self.assertTrue(self.engine.instances[0].closed)

    def test_busy_model_lane_does_not_queue_or_mutate_streams(self):
        self.manager._slot.acquire()
        try:
            with self.assertRaises(OnlineBusy):
                self.manager.accept(self.packet())
            self.assertFalse(self.manager.streams)
        finally:
            self.manager._slot.release()

    def test_chain_binds_model_session_order_finish_and_exact_audio(self):
        from lecture_copilot.asr.online import chain_sha256
        packet = self.packet()
        values = [chain_sha256(packet, 'a' * 64), chain_sha256(packet, 'b' * 64),
            chain_sha256(replace(packet, session=str(uuid4())), 'a' * 64),
            chain_sha256(replace(packet, finish=True), 'a' * 64),
            chain_sha256(replace(packet, pcm=b'\2\0' * 1600), 'a' * 64)]
        self.assertEqual(len(set(values)), len(values))

    def test_cleanup_releases_other_sessions_even_when_one_decoder_close_fails(self):
        self.manager.accept(self.packet())
        self.manager.accept(replace(self.packet(), session=str(uuid4())))
        def failed_close(): raise RuntimeError('synthetic close failure')
        self.engine.instances[0].close = failed_close
        with self.assertRaises(OnlineFailed): self.manager.close()
        self.assertFalse(self.manager.streams)
        self.assertTrue(self.engine.instances[1].closed)


if __name__ == '__main__':
    unittest.main()

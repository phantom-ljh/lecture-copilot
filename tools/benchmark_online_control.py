"""Accelerated logical-hour protocol accounting; never a native accuracy/latency test."""
import argparse
import hashlib
import json
from pathlib import Path
import time
import tracemalloc
from uuid import uuid4

from lecture_copilot.asr.online import OnlineSessions, Packet, ZERO_CHAIN


class CounterDecoder:
    def __init__(self, engine):
        self.engine, self.count = engine, 0
        engine.live += 1
        engine.peak_live = max(engine.peak_live, engine.live)

    def step(self, pcm):
        self.count += len(pcm) // 2
        self.engine.received += len(pcm) // 2
        return 'synthetic-counter-' + str(self.count), False

    def finish(self):
        return 'synthetic-counter-' + str(self.count), 0

    def close(self):
        self.engine.live -= 1


class CounterEngine:
    manifest_sha256 = 'a' * 64

    def __init__(self):
        self.received = self.created = self.live = self.peak_live = 0

    def create(self):
        self.created += 1
        return CounterDecoder(self)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=int, choices=(300, 3600), default=3600)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists(): raise ValueError('new report path required')
    engine = CounterEngine()
    manager = OnlineSessions(engine)
    session, chain = str(uuid4()), ZERO_CHAIN
    duplicate_packets = endpoints = 0
    tracemalloc.start()
    started = time.monotonic()
    try:
        for sequence in range(args.seconds * 10):
            packet = Packet(session, sequence, sequence * 1600, b'\0\0' * 1600, chain)
            result = manager.accept(packet)
            endpoints += len(result['endpoints'])
            chain = result['source_chain_sha256']
            if sequence % 100 == 0:
                replayed = manager.accept(packet)
                if not replayed['replayed'] or replayed['source_chain_sha256'] != chain:
                    raise ValueError('retry source binding failed')
                duplicate_packets += 1
        final = manager.accept(Packet(session, args.seconds * 10, args.seconds * 16000,
                                      b'', chain, True))
        endpoints += len(final['endpoints'])
        if engine.received != args.seconds * 16000 or engine.live != 0 or not final['closed']:
            raise ValueError('logical timeline did not drain exactly')
        _, peak = tracemalloc.get_traced_memory()
        report = {'schema_version': '1', 'scope': 'accelerated_synthetic_online_protocol_accounting',
            'logical_audio_seconds': args.seconds, 'wall_seconds': time.monotonic() - started,
            'packet_seconds': .1, 'accepted_input_packets': args.seconds * 10,
            'identical_retry_packets': duplicate_packets, 'decoder_created': engine.created,
            'decoder_peak_live': engine.peak_live, 'decoder_live_after_finish': engine.live,
            'endpoint_events': endpoints, 'native_decoder_input_samples': None,
            'synthetic_decoder_input_samples': engine.received,
            'python_tracemalloc_peak_bytes': peak, 'source_chain_binding_verified': True,
            'actual_native_inference_measured': False, 'actual_browser_measured': False,
            'one_hour_wall_clock_endurance_verified': False, 'accuracy_measured': False,
            'notes': ['Counter decoder, zero PCM and accelerated time; not speech recognition.',
                'One hour is a logical source timeline, not one hour of elapsed runtime.',
                'Tracemalloc covers this Python controller, not ONNX/native model memory.',
                'No audio history or transcript history is retained by this controller.']}
        with args.output.open('x') as stream: json.dump(report, stream, indent=2); stream.write('\n')
        print(json.dumps(report))
    finally:
        manager.close()
        tracemalloc.stop()


if __name__ == '__main__': main()

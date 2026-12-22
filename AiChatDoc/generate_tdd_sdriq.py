#!/usr/bin/env python3
"""
generate_tdd_sdriq.py

Generates a synthetic 3GPP-style 10 ms TDD baseband IQ recording in SDRangel's
native .sdriq format (32-byte header + interleaved 16-bit signed I/Q samples).

Frame structure (10 ms period):
  - 0.0 ms to 7.0 ms : Strong wideband Downlink burst (-10 dBFS)
  - 7.0 ms to 8.0 ms : Guard Period (noise floor only)
  - 8.0 ms to 10.0 ms: Weak narrowband Uplink CW tone (-55 dBFS @ +450 kHz offset)
"""

import argparse
import struct
import time
import zlib
import numpy as np


def build_sdriq_header(
    sample_rate: int,
    center_freq_hz: int,
    start_timestamp_ms: int,
    sample_size_bits: int = 16,
) -> bytes:
    """
    Constructs the 32-byte SDRangel .sdriq file header:
      - bytes 0..3   : sampleRate (uint32 LE)
      - bytes 4..11  : centerFrequency (uint64 LE)
      - bytes 12..19 : startTimeStamp in ms since epoch (uint64 LE)
      - bytes 20..23 : sampleSize in bits, 16 or 24 (uint32 LE)
      - bytes 24..27 : filler / reserved (uint32 LE = 0)
      - bytes 28..31 : CRC32 of bytes 0..27 (uint32 LE)
    """
    header_no_crc = struct.pack(
        "<IQQII",
        int(sample_rate),
        int(center_freq_hz),
        int(start_timestamp_ms),
        int(sample_size_bits),
        0,
    )
    crc = zlib.crc32(header_no_crc) & 0xFFFFFFFF
    return header_no_crc + struct.pack("<I", crc)


def generate_tdd_iq(
    output_path: str,
    sample_rate: int = 5_000_000,
    center_freq_hz: int = 3_500_000_000,
    duration_sec: float = 2.0,
    frame_period_ms: float = 10.0,
    drift_ppb: float = 0.0,
    ul_tone_offset_hz: float = 450_000.0,
    seed: int = 42,
) -> None:
    rng = np.random.default_rng(seed)
    total_samples = int(round(sample_rate * duration_sec))
    effective_sr = sample_rate * (1.0 + drift_ppb * 1e-9)
    samples_per_frame = effective_sr * (frame_period_ms / 1000.0)

    # Sample indices and fractional position within each TDD frame [0.0, 1.0)
    n = np.arange(total_samples, dtype=np.float64)
    frame_phase = np.mod(n, samples_per_frame) / samples_per_frame

    # Thermal noise floor (~ -90 dBFS)
    noise_sigma = 10 ** (-90.0 / 20.0) / np.sqrt(2.0)
    iq = noise_sigma * (
        rng.standard_normal(total_samples) + 1j * rng.standard_normal(total_samples)
    )

    # 1. Downlink slot: 0% to 70% of frame (0.0 - 7.0 ms), wideband burst at -10 dBFS
    dl_mask = frame_phase < 0.70
    dl_count = int(np.count_nonzero(dl_mask))
    if dl_count > 0:
        dl_amp = 10 ** (-10.0 / 20.0) / np.sqrt(2.0)
        dl_burst = dl_amp * (
            rng.standard_normal(dl_count) + 1j * rng.standard_normal(dl_count)
        )
        # Simple 5-tap moving average to shape wideband OFDM-like spectrum
        kernel = np.ones(5, dtype=np.float64) / np.sqrt(5.0)
        dl_burst = np.convolve(dl_burst, kernel, mode="same")
        iq[dl_mask] += dl_burst

    # 2. Guard period: 70% to 80% (7.0 - 8.0 ms) -> noise floor only

    # 3. Uplink slot: 80% to 100% (8.0 - 10.0 ms), weak CW tone at -55 dBFS
    ul_mask = frame_phase >= 0.80
    if np.any(ul_mask):
        ul_amp = 10 ** (-55.0 / 20.0)
        t_ul = n[ul_mask] / float(sample_rate)
        iq[ul_mask] += ul_amp * np.exp(1j * 2.0 * np.pi * ul_tone_offset_hz * t_ul)

    # Clip and quantize to signed 16-bit integer (I, Q interleaved)
    iq = np.clip(iq, -0.999, 0.999)
    scale = 32767.0
    interleaved = np.empty(total_samples * 2, dtype="<i2")
    interleaved[0::2] = np.round(iq.real * scale).astype("<i2")
    interleaved[1::2] = np.round(iq.imag * scale).astype("<i2")

    header = build_sdriq_header(
        sample_rate=sample_rate,
        center_freq_hz=center_freq_hz,
        start_timestamp_ms=int(time.time() * 1000),
        sample_size_bits=16,
    )

    with open(output_path, "wb") as f:
        f.write(header)
        f.write(interleaved.tobytes())

    print(
        f"[OK] Wrote {output_path}: {total_samples} samples "
        f"({duration_sec:.2f}s @ {sample_rate/1e6:.2f} MSPS, drift={drift_ppb} ppb)"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate synthetic TDD IQ recording (.sdriq) for SDRangel testing."
    )
    parser.add_argument("--out", default="/tmp/tdd_test.sdriq", help="Output .sdriq file path")
    parser.add_argument("--sr", type=int, default=5_000_000, help="Sample rate in Hz (default: 5000000)")
    parser.add_argument("--fc", type=int, default=3_500_000_000, help="Center frequency in Hz")
    parser.add_argument("--duration", type=float, default=2.0, help="Recording duration in seconds")
    parser.add_argument("--drift-ppb", type=float, default=0.0, help="Simulated clock drift in ppb")
    args = parser.parse_args()

    generate_tdd_iq(
        output_path=args.out,
        sample_rate=args.sr,
        center_freq_hz=args.fc,
        duration_sec=args.duration,
        drift_ppb=args.drift_ppb,
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
test_gated_spectrum_api.py

Automates SDRangel via its HTTP REST API (default http://127.0.0.1:8091) during
CI screen recording:
  1. Switches DeviceSet 0 source to FileInput and loads the synthetic .sdriq file.
  2. Enables looping playback and starts acquisition.
  3. Adds the ChannelAnalyzer plugin to DeviceSet 0.
  4. Sweeps Gate Delay from the Downlink slot (0 us) across the Guard Period
     (7200 us) into the Uplink slot (8200 us) so the recorded MP4 video clearly
     demonstrates downlink suppression and weak uplink signal isolation.
"""

import argparse
import sys
import time
import requests


def wait_for_sdrangel(base_url: str, timeout_sec: float = 30.0) -> None:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            resp = requests.get(f"{base_url}/sdrangel", timeout=2.0)
            if resp.status_code == 200:
                print("[OK] Connected to SDRangel REST API.")
                return
        except requests.RequestException:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"SDRangel REST API at {base_url} did not respond within {timeout_sec}s")


def configure_file_input(base_url: str, iq_path: str) -> None:
    # Select FileInput hardware plugin on DeviceSet 0
    resp = requests.put(
        f"{base_url}/sdrangel/deviceset/0/device",
        json={"hwType": "FileInput", "direction": 0},
        timeout=5.0,
    )
    resp.raise_for_status()
    print("[OK] Selected FileInput on DeviceSet 0.")

    # Configure file path and enable loop playback
    settings_payload = {
        "deviceHwType": "FileInput",
        "direction": 0,
        "fileInputSettings": {
            "fileName": iq_path,
            "loop": 1,
            "accelerationFactor": 1,
        },
    }
    resp = requests.patch(
        f"{base_url}/sdrangel/deviceset/0/device/settings",
        json=settings_payload,
        timeout=5.0,
    )
    resp.raise_for_status()
    print(f"[OK] Loaded synthetic IQ file: {iq_path} (loop=1)")

    # Start RX acquisition
    resp = requests.post(f"{base_url}/sdrangel/deviceset/0/device/run", timeout=5.0)
    resp.raise_for_status()
    print("[OK] Started FileInput streaming.")


def add_channel_analyzer(base_url: str) -> int:
    resp = requests.post(
        f"{base_url}/sdrangel/deviceset/0/channel",
        json={"channelType": "ChannelAnalyzer", "direction": 0},
        timeout=5.0,
    )
    resp.raise_for_status()

    # Query DeviceSet 0 to retrieve the newly created channel index
    ds_info = requests.get(f"{base_url}/sdrangel/deviceset/0", timeout=5.0).json()
    channels = ds_info.get("channels", [])
    channel_index = channels[-1]["index"] if channels else 0
    print(f"[OK] Added ChannelAnalyzer at index {channel_index}.")
    return channel_index


def set_gate_parameters(
    base_url: str,
    channel_index: int,
    gate_enabled: bool,
    gate_period_us: float,
    gate_delay_us: float,
    gate_length_us: float,
    drift_trim_ppb: float = 0.0,
) -> None:
    payload = {
        "channelType": "ChannelAnalyzer",
        "direction": 0,
        "ChannelAnalyzerSettings": {
            "inputFrequencyOffset": 0,
            "bandwidth": 2_000_000,
            "gateEnabled": 1 if gate_enabled else 0,
            "gatePeriodUs": gate_period_us,
            "gateDelayUs": gate_delay_us,
            "gateLengthUs": gate_length_us,
            "driftTrimPpb": drift_trim_ppb,
        },
    }
    resp = requests.patch(
        f"{base_url}/sdrangel/deviceset/0/channel/{channel_index}/settings",
        json=payload,
        timeout=5.0,
    )
    resp.raise_for_status()
    print(
        f"[STEP] gateEnabled={gate_enabled}, period={gate_period_us}us, "
        f"delay={gate_delay_us}us, length={gate_length_us}us, drift={drift_trim_ppb}ppb"
    )


def run_test_sequence(base_url: str, iq_path: str, step_dwell_sec: float = 3.0) -> None:
    wait_for_sdrangel(base_url)
    configure_file_input(base_url, iq_path)
    time.sleep(1.5)

    ch_idx = add_channel_analyzer(base_url)
    time.sleep(1.5)

    # Step 1: Un-gated baseline (strong -10 dBFS DL masks weak -55 dBFS UL)
    set_gate_parameters(base_url, ch_idx, False, 10000.0, 0.0, 1500.0)
    time.sleep(step_dwell_sec)

    # Step 2: Gate aligned to Downlink slot (0 - 1.5 ms) -> shows strong wideband DL
    set_gate_parameters(base_url, ch_idx, True, 10000.0, 500.0, 1500.0)
    time.sleep(step_dwell_sec)

    # Step 3: Gate aligned to Guard Period (7.1 - 7.9 ms) -> noise floor only
    set_gate_parameters(base_url, ch_idx, True, 10000.0, 7100.0, 800.0)
    time.sleep(step_dwell_sec)

    # Step 4: Gate aligned to Uplink slot (8.2 - 9.7 ms) -> reveals hidden -55 dBFS UL tone
    set_gate_parameters(base_url, ch_idx, True, 10000.0, 8200.0, 1500.0)
    time.sleep(step_dwell_sec + 1.0)

    # Stop acquisition cleanly
    requests.delete(f"{base_url}/sdrangel/deviceset/0/device/run", timeout=5.0)
    print("[OK] Completed gated spectrum functional sweep.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Drive SDRangel REST API to test Time-Gated Spectrum functionality."
    )
    parser.add_argument("--url", default="http://127.0.0.1:8091", help="SDRangel REST API base URL")
    parser.add_argument("--iq", default="/tmp/tdd_test.sdriq", help="Path to synthetic .sdriq file")
    parser.add_argument("--dwell", type=float, default=3.0, help="Seconds to hold each gate step for video capture")
    args = parser.parse_args()

    try:
        run_test_sequence(args.url, args.iq, args.dwell)
    except Exception as exc:
        print(f"[ERROR] E2E test failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

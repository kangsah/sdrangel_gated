# Time-gated spectrum implementation plan: SDRangel with bladeRF 2.0 micro xA4

## 1. Purpose

This document turns the two attached PDFs into an implementation plan for SDRangel:

- `Complete_Technical_Plan_Time_Gated_Spectrum.pdf`
- `Updated_Plan_Time_Gated_Spectrum_1PPS.pdf`

The target hardware is a **Nuand bladeRF 2.0 micro xA4**, running in SDRangel through the existing bladeRF 2.0 source and MIMO plugins. LTE TDD is the initial test case; the gate should remain configurable so that other repeating TDD patterns can use the same mechanism.

The end goal is to let an operator isolate a repeating time slot in a TDD signal:

```text
Radio frame/period: e.g. 10,000 us
Gate delay:         e.g. 1,500 us
Gate length:        e.g. 100 us

Frame timeline:
|-- gating excluded --| gate --|-- gating excluded ----------------|
0 us                 1500 us   1600 us
```

The gate uses the bladeRF FPGA timestamp as its timing source rather than IQ trigger level or host-wall-clock timing. Automatic drift calibration may analyze recurring IQ features to estimate the correction; it does not replace sample timestamps as the gate timing source.

---

## 2. Executive recommendation

**Use a three-layer design:**

| Layer | Responsibility | Recommended implementation |
|---|---|---|
| bladeRF 2.0 input plugin | Configure Rx, metadata timestamps, 1 PPS trigger, clock source, and overrun reporting | Modify `plugins/samplesource/bladerf2input/` and reuse `plugins/samplemimo/bladerf2mimo/` patterns |
| SDRangel DSP pipeline | Carry packet timing through decimation/channelization and calculate a repeating gate | Add timestamp sidecars to the sample path and implement gating in the Channel Analyzer |
| UI/WebAPI | Persist anchor, clock, period, delay, length, and drift settings | Extend existing bladeRF source settings and Channel Analyzer settings plus OpenAPI models |

Do not begin with custom FPGA gate logic. libbladeRF's metadata format already provides:

- A 64-bit FPGA timestamp for the first sample in a valid received block.
- The actual contiguous sample count.
- An overrun status flag.

A custom VCTCXO adjustment or FPGA gate is optional. Repeated PPS edge timestamp capture must be implemented using a verified mechanism; if the existing FPGA/API cannot provide it, the required capture mechanism is part of this implementation, not deferred merely because hardware testing is later.

Initial hardware testing is **TCXO-only**: no external 10 MHz reference and no 1 PPS input are required. Implement manual drift trim and button-started automatic drift calibration both with and without 1 PPS now. Hardware tests requiring 1 PPS or 10 MHz are deferred, not their implementations.

The implementation is still required to be **hardware-ready for both later inputs** even though they are not connected during the initial test. The source plugin and settings model must include the 10 MHz clock and 1 PPS anchor states from the start, with safe TCXO-only fallback when either external input is absent. This avoids a later redesign of the timestamp/gate pipeline.

### Backward-compatibility rule

Gating has a separate three-state operating model in addition to normal bladeRF settings:

| State | BladeRF Rx behavior | Channel Analyzer behavior |
|---|---|---|
| Normal / Gate Disabled | Existing `BLADERF_FORMAT_SC16_Q11`, no gate metadata or trigger activation | Existing time and frequency processing unchanged |
| Gate Configuration | Metadata timestamps enabled; scheduled RX starts with TCXO, or the J51-1 PPS trigger starts when PPS is available | Time-domain complete IQ remains visible; gate parameters can be adjusted and calibration can be observed without final gated spectrum activation |
| Gate Enabled | Metadata timestamps plus the configured anchor mode are active | Time-domain remains complete; spectrum/waterfall apply gate filtering and fixed-size FFT zero-padding |

All gating-related behavior in `bladerf2input` and `ChannelAnalyzer` is conditional on being in Gate Configuration or Gate Enabled:

- When Normal / Gate Disabled is active, bladeRF 2.0 RX must retain the existing `BLADERF_FORMAT_SC16_Q11` streaming behavior.
- When Normal / Gate Disabled is active, no trigger arm/disarm, external-clock, timestamp-sidecar, or gate-filter behavior may alter normal SDRangel operation.
- Entering Gate Configuration starts the metadata RX setup. In Automatic PPS mode, use 1 PPS-triggered RX if validated; otherwise use scheduled RX with TCXO and no warning.
- If External 1 PPS is explicitly selected and PPS status is unknown or J51-1 does not fire/validate, show a warning and fall back to scheduled TCXO RX.
- 10 MHz remains an independent clock selection: external 10 MHz can be used with either scheduled RX or 1 PPS; otherwise use onboard TCXO.
- Entering Gate Enabled activates spectrum/waterfall gated FFT processing on top of the selected anchor mode.
- Leaving Gate Enabled or Gate Configuration returns the normal RX format and stream lifecycle and restores ordinary SDRangel operation.
- Changes must be confined to opt-in gate code paths. Existing decimation, MIMO, gain, frequency, GUI, WebAPI, channelization, spectrum, and scope behavior must continue to use the existing code when gating is disabled.

This rule is implemented at runtime so an existing bladeRF user does not need a different plugin, firmware data path, or application mode.

### Gate state state machine

```mermaid
stateDiagram-v2
    [*] --> Normal
    Normal --> GateConfiguration: Enter configuration
    GateConfiguration --> GateEnabled: Start gated output
    GateEnabled --> GateConfiguration: Stop gated output / adjust
    GateConfiguration --> Normal: Exit configuration
    GateEnabled --> Normal: Exit gate mode

    GateConfiguration --> GateConfiguration: 1 PPS available -> PPS anchor
    GateConfiguration --> GateConfiguration: No PPS -> scheduled TCXO RX
```

In LTE TDD mode, the default gate period is 10,000 us (one LTE radio frame). General TDD support is achieved by making period, delay, and length configurable.

---

## 3. Hardware facts and constraints

The bladeRF 2.0 micro xA4 is suitable for the project:

- RF range: approximately 47 MHz to 6 GHz.
- Maximum ADC sample rate: 61.44 MS/s.
- Filtered instantaneous bandwidth: up to approximately 56 MHz.
- USB 3.0 SuperSpeed interface.
- 2x2 MIMO hardware support.
- On-board VCTCXO capable of lock to an external 10 MHz reference through the analog PLL.

For this project:

| Item | bladeRF 2.0 A4 detail | Plan |
|---|---|---|
| 1 PPS input | J51 pin 1 is `BLADERF_TRIGGER_J51_1` / `mini_exp[1]` | Use as the hardware trigger slave input |
| External clock | bladeRF external clock input/clock buffer selection | Use `CLOCK_SELECT_EXTERNAL` and an external 10 MHz reference |
| Trigger model | Same-rate devices synchronize within +/- 1 sample according to libbladeRF | Arm once at stream start, not once per frame |
| Receive format | `BLADERF_FORMAT_SC16_Q11_META` | Required for packet timestamps and overrun reporting |
| FPGA timestamp | Free-running counter increments with the selected sample rate | Source of truth for gate phase |
| Initial clock mode | On-board TCXO/VCTCXO | Manual or button-started signal-based automatic drift trim |
| Initial PPS mode | Disabled | Implement PPS anchor and automatic calibration now; defer physical hardware validation |
| Ubuntu 26.04 host package | `libbladerf2 0.2024.05-1build1` | Provides libbladeRF host API |
| Ubuntu 26.04 xA4 FPGA package | `bladerf-fpga-hostedxa4 0.2024.05-1build1` | Downloads and verifies hosted xA4 FPGA v0.14.0 |

**Important:** 1 PPS and 10 MHz are independent functions:

1. 10 MHz improves RF clock accuracy and stability.
2. 1 PPS establishes an absolute trigger start.

The application should allow them to be configured independently. 1 PPS availability does not require a warning when no 1 PPS input is selected or the automatic mode falls back to scheduled RX. A warning is displayed only when the user explicitly selects External 1 PPS and its J51-1 status is unknown or the 1 PPS signal does not fire/validate.

### Hardware-readiness requirements

Even in TCXO-only MVP builds, all of the following must be prepared:

| Capability | MVP implementation requirement | Future activation |
|---|---|---|
| 10 MHz external reference | Persist clock-source setting and implement `CLOCK_SELECT_ONBOARD` / `CLOCK_SELECT_EXTERNAL` calls behind the existing bladeRF device abstraction | Select External 10 MHz in the UI or WebAPI, then confirm PLL/clock status before sampling |
| 1 PPS trigger | Keep J51-1 trigger initialization, disarm, and status code in the bladeRF source plugin | Select External 1 PPS, arm the RX trigger once, and capture `T0` |
| Automatic 1 PPS drift calibration | Implement button-driven calibration and a verified repeated-edge timestamp capture path; exercise with simulated events | Connect and validate PPS hardware and timestamp accuracy |
| 1 PPS + 10 MHz together | Maintain independent clock/anchor state variables; never infer one from the other | Enable both controls and validate lock/trigger before stream start |
| Missing external inputs | Default to onboard TCXO and scheduled RX; do not report 1 PPS as armed | Do not show a warning if 1 PPS was not explicitly selected; remain silently usable |
| 1 PPS explicitly selected | Use J51-1 trigger mode and validate its status | Warn only if status is unknown or the J51-1 PPS signal does not fire/validate |
| Runtime/reconnection | Implement stream-stop/disarm and stream-start/re-arm paths consistently | Re-arm after device reconnect or configuration change |
| Metadata gate pipeline | Activate metadata timestamp support in Gate Configuration or Gate Enabled, including TCXO-only operation | Normal mode keeps the existing Rx format unchanged |

The 10 MHz and 1 PPS code paths may remain inactive behind UI/WebAPI settings during initial tests, but their configuration fields, functional implementations, stream lifecycle, and trigger/disarm methods must exist. Automatic calibration must not pretend that unverified PPS event capture is available; resolving and implementing the actual capture mechanism is a prerequisite, not a hardware-test deferral.

---

## 4. System architecture

```mermaid
flowchart LR
    GPS[GPSDO or rubidium\n1 PPS + optional 10 MHz] -->|1 PPS J51-1| BR[bladeRF 2.0 A4]
    GPS -->|10 MHz external clock| BR
    BR -->|USB 3.0 SC16 IQ| RX[BladeRF2InputThread]
    RX -->|IQ + packet metadata| SF[Timestamp-aware sample path]
    SF --> DEC[Existing decimator / channelizer]
    DEC --> TD[Time-domain scope / complete IQ]
    DEC --> GA[Frequency-domain gate]
    GA -->|Discard outside gate| DISC[Discard]
    GA -->|Retain in-gate IQ| FFTIN[Fixed-length FFT input]
    FFTIN --> ZP[Zero I/Q padding to FFT size N]
    ZP --> FFT[Spectrum / waterfall]
```

The packet metadata must be preserved alongside the IQ sample block:

```cpp
struct BladeRFPacketTiming
{
    quint64 timestamp;       // FPGA timestamp of first contiguous IQ sample
    quint32 actualCount;     // Valid I/Q sample count, not buffer allocation size
    quint32 status;          // e.g. BLADERF_META_STATUS_OVERRUN
};
```

`timestamp + sample_index` is the absolute FPGA time of each sample in that packet. Do not derive packet time by accumulating sample counts after an overrun.

---

## 5. Source timing modes

### Automatic gate configuration selection

When the operator enters Gate Configuration, the bladeRF source evaluates the available timing inputs:

```text
if External 1 PPS is selected:
    if J51-1 status is known and PPS fires/validates:
        anchor = External 1 PPS
    else:
        anchor = Scheduled RX
        show PPS validation warning
elif 1 PPS input is detected and validated in Automatic mode:
    anchor = External 1 PPS
else:
    anchor = Scheduled RX
    clock = onboard TCXO unless External 10 MHz is available and selected

if external 10 MHz is selected and locked:
    clock = External 10 MHz
else:
    clock = onboard TCXO
```

Detection must be hardware-status based. Do not infer PPS availability solely from a saved setting.

PPS warning policy:

| Case | PPS anchor selection | Warning |
|---|---|---|
| PPS is not available and no PPS mode is selected | Scheduled RX | No warning |
| Automatic mode detects no usable PPS | Scheduled RX | No warning |
| External 1 PPS is explicitly selected and status is unknown | Scheduled RX fallback | Show PPS validation warning |
| External 1 PPS is explicitly selected and J51-1 does not fire/validate | Scheduled RX fallback | Show PPS validation warning |
| External 1 PPS is explicitly selected and validates | 1 PPS-triggered RX | No warning |

Gate Configuration is not the normal mode: its purpose is to establish the metadata T0/anchor and allow gate delay, length, period, and drift trim to be adjusted live. Gate Enabled is the separate state that turns on gated spectrum/waterfall output.

### 5.1 Mode A: scheduled RX, no external 1 PPS

This is the initial standalone mode.

1. Check the selected bladeRF hardware identity and build-time API availability as described below.
2. Call `bladerf_sync_config()` with `BLADERF_FORMAT_SC16_Q11_META`, then enable the required RX channel(s) using `bladerf_enable_module()`.
3. Query `bladerf_get_timestamp(dev, BLADERF_RX, &now)` and select a future timestamp `T0 = now + margin`.
4. Zero-initialize `bladerf_metadata`, set `meta.flags = 0` and `meta.timestamp = T0`, and call `bladerf_sync_rx()` with a timeout long enough to reach `T0`. Scheduled RX is selected by clearing `BLADERF_META_FLAG_RX_NOW`; there is no separate `RX_AT_TIME` flag in the 2024.05 API.
5. After the first successful scheduled read, continue metadata RX without intentionally omitting samples. For scheduled reads, advance the requested timestamp appropriately; for immediate reads, set `BLADERF_META_FLAG_RX_NOW` and use the returned first-sample timestamp. Detect discontinuities and honor `meta.actual_count` and overrun status.
6. Publish the anchor as ready only after successful startup and valid metadata; let the operator manually align the gate by changing Gate Delay. A scheduled sample counter anchor is not an absolute UTC reference.

For a 61.44 MS/s stream, 50 ms is approximately:

```text
50 ms * 61,440,000 = 3,072,000 FPGA ticks
```

The FPGA sample counter continues advancing after `now` is read. Host scheduling, USB communication, and stream startup take time, so requesting exactly `now` could target samples already passed by the time the scheduled read is processed. Adding a margin gives the request time to reach the receive path before `T0` and reduces the chance of `BLADERF_ERR_TIME_PAST`.

The 50 ms is an illustrative startup margin, not a guaranteed minimum or a frame/UTC reference; validate an appropriate value on the target system. Use a receive timeout that covers the margin plus stream and transfer latency. A margin that is too short can still cause a late-start error; a longer margin increases startup latency. Report failures and use the bounded retry policy below rather than assuming any fixed margin guarantees success.

#### bladeRF hardware identification

Before entering either Gate Configuration or Gate Enabled for the bladeRF source, verify the **selected device**, not just the first device found. Here "version 2" means the hardware generation, not the libbladeRF, firmware, or FPGA version. In libbladeRF 2024.05, `bladerf_get_board_name()` identifies the original x40/x115 as `bladerf1` and the bladeRF Micro as `bladerf2`. The existing `DeviceBladeRF2::enumOriginDevices()` already filters on `bladerf2`; reuse the selected device and existing shared-device lifecycle rather than opening a competing handle or disrupting RX/TX buddies.

| Condition | Required result |
|---|---|
| No bladeRF is found, or the selected device is no longer present | Report an explicit "bladeRF device not found" error; do not start gate configuration. If a selected serial is known, include it and do not silently select a different unit. |
| Selected board is `bladerf1` | Report "Unsupported bladeRF hardware: bladeRF 2.0 is required"; do not start gate configuration. |
| Selected board is `bladerf2` | Continue with the metadata, FPGA and scheduled/triggered RX checks; a board name alone does not establish that they will succeed or distinguish an xA4 from an xA9. |
| Board cannot be identified, or is an unrecognized model | Report that the model cannot be identified or is unsupported; do not assume it is compatible or call it an older model. Support for any future generation requires explicit validation. |
| Enumeration or open fails | Report the actual operation and available libbladeRF error details; distinguish a negative enumeration error or permission/USB/open failure from an empty device list. Do not claim no device exists when discovery failed. |

Use the existing device enumeration/selection flow and `bladerf_get_board_name()` on an appropriate valid device handle. Where enumeration is needed, `bladerf_get_device_list()` returns a count or a negative error and its list must be freed with `bladerf_free_device_list()`. Since the existing bladeRF 2 list filters out bladeRF 1 devices, retain or obtain enough diagnostic information to distinguish an empty list from an accessible unsupported board without altering normal device discovery. If a board cannot be opened, surface the open error rather than guessing its model.

Surface these errors in the gate configuration UI and relevant API status, keep the gate unavailable, and do not claim a timing anchor. On disconnect during gated operation, stop the gated stream and report the device loss. These checks are specific to the requested bladeRF gate workflow: do not introduce errors on application startup or change existing Normal mode and unrelated SDR devices.

#### Scheduled RX availability and error reporting

Ubuntu 26.04 lists `libbladerf-dev` and `libbladerf2` as `0.2024.05-1build1`. Nuand's corresponding `2024.05` source includes a scheduled metadata RX example using `meta.flags = 0`, `bladerf_get_timestamp()` and `bladerf_sync_rx()`. This confirms the API design, **not** that a particular installed library, loaded FPGA image, USB connection, or device will work. Check the actual installation and validate it on hardware.

| Check | Requirement and behavior on failure |
|---|---|
| Build-time API | Use a CMake compile-and-link check against the selected headers and library for `bladerf_metadata`, `BLADERF_FORMAT_SC16_Q11_META`, `BLADERF_META_FLAG_RX_NOW`, `bladerf_sync_config()`, `bladerf_enable_module()`, `bladerf_get_timestamp()`, and `bladerf_sync_rx()`. Do not test for a nonexistent scheduled-RX flag. If the check fails, build the existing normal path without scheduled gating where feasible, and report a clear scheduled-RX-unavailable error if a gate state requests it. If the user explicitly requires this feature at build time, fail configuration with an actionable diagnostic instead. |
| Installed library / FPGA | Record the actual runtime library, device firmware, FPGA configured state and FPGA version using libbladeRF version/status APIs where available. A package version or successful compile/link is not proof of runtime capability. An incompatible dynamically linked library can prevent plugin loading before a runtime check; report that dependency/load error through the existing plugin diagnostics rather than promising it can always be recovered inside the plugin. |
| Start and exercise | Check every result from metadata configuration, RX enablement, timestamp query and the first scheduled read. Confirm the result is consistent with the requested timestamp and inspect metadata status and valid sample count; do not claim readiness based only on a version check. There is no established standalone public scheduled-RX capability query in the sources cited here. |
| Unsupported or failed API | Show a gate-specific error with the failing operation, numeric return code, `bladerf_strerror()` text, and relevant library/FPGA versions. Distinguish `BLADERF_ERR_UNSUPPORTED` when returned from general device, configuration, USB or library failures; do not label every error as unsupported hardware. |
| Late timestamp or timeout | Report `BLADERF_ERR_TIME_PAST` as a missed scheduled start, not a missing API. Report timeout separately and include the configured margin/timeout; it alone does not establish why RX failed. A retry, if implemented, must use a fresh timestamp, bounded attempts and visible diagnostics. |
| Invalid/overrun metadata | Do not treat an overrun, discontinuity or invalid sample count as proof of successful alignment; report it and recover or fail according to the stream policy. Never read beyond `actual_count`. |

If scheduled RX is required but cannot be established, **do not silently switch to RX_NOW, claim a scheduled anchor, or enter Gate Enabled**. Leave the gate unavailable, expose the error to the GUI and API, clean up the attempted metadata stream, and safely restore or retain the existing Normal RX path. This error is distinct from a PPS warning: lack of PPS alone remains warning-free unless External 1 PPS was explicitly selected under the policy above. A PPS-to-scheduled fallback is usable only if the scheduled startup actually succeeds.

### 5.2 Mode B: external 1 PPS

This mode is selected when J51-1 is wired to a 1 PPS source.

Physical PPS testing is deferred for the initial Ubuntu 26.04 test; the PPS implementation is not deferred. The Ubuntu packages provide the following host and FPGA components, subject to verification on the installed device:

- `libbladerf2 0.2024.05-1build1` supplies the metadata and trigger APIs.
- `bladerf-fpga-hostedxa4 0.2024.05-1build1` downloads `hostedxA4.rbf` at FPGA version v0.14.0 from Nuand and verifies it with its package-provided MD5/SHA256 checksums.
- v0.14.0 is newer than the FPGA v0.6.0 trigger capability and supports J51-1 trigger input on the xA4.
- The same libbladeRF/FPGA generation supports `BLADERF_FORMAT_SC16_Q11_META` timestamps and overrun metadata.

1. Configure the bladeRF Rx channel.
2. Configure and enable metadata streaming.
3. If a 10 MHz input is present, set `CLOCK_SELECT_EXTERNAL`.
4. Initialize:

```cpp
bladerf_trigger trigger;
bladerf_trigger_init(
    dev,
    BLADERF_RX,
    BLADERF_TRIGGER_J51_1,
    &trigger);

trigger.role = BLADERF_TRIGGER_ROLE_SLAVE;
bladerf_trigger_arm(dev, &trigger, true, 0, 0);
```

5. Arm once before the stream starts.
6. Enable the Rx module and call `bladerf_sync_rx()` in continuous mode.
7. Record the first returned packet's metadata timestamp. Do not equate it to the PPS edge without verifying the edge-to-sample relationship; establish `T0` using the validated capture/alignment mechanism.
8. Keep streaming; do not re-arm every frame.

Official libbladeRF documentation states that trigger synchronization across same-rate devices is within +/- 1 sample. The gate therefore must be capable of a small offset calibration.

The desired absolute UTC alignment uses a rising 1 PPS edge as a UTC-second anchor after its relationship to the sample counter and UTC second is established and validated. PPS alone does not provide the UTC second number, and the first returned sample is not proven to be the edge. The operator configures gate delay and length directly; an additional frame-phase reference is needed if the gate must align to a particular LTE frame rather than merely to a selected phase of the UTC second. The implementation will store:

- `T0`: FPGA timestamp of the PPS-aligned stream start.
- `gateDelayUs`: operator-selected delay from `T0`.
- `gateLengthUs`: operator-selected gate length.

---

## 6. Timestamp and gate calculation

For packet `p`, sample index `i`, first packet timestamp `Ts`, and I/Q sample at index `i`:

```text
Tsample = Ts + i
elapsed = Tsample - T0
phase   = elapsed mod Neff
```

For gate period `Pus` and drift `Dppb`:

```text
Neff = Fs * (Pus / 1e6) * (1 + Dppb / 1e9)
```

Example:

```text
Fs = 61.44 MS/s
P = 10,000 us
D = 750 ppb

Neff = 61,440,000 * 0.010 * (1 + 750e-9)
     = 614,400.4608 FPGA ticks
```

This is intentionally fractional. The host should preserve fractional phase or use fixed-point; do not round `N_eff` to an integer at stream start.

### Gate test

Convert effective phase to microseconds or compare fixed-point ticks:

```text
inside_gate =
    phase_us >= GateDelayUs &&
    phase_us <  GateDelayUs + GateLengthUs
```

At the gate boundary, include samples on the lower bound and exclude samples on the upper bound.

### Gate-window filtering and FFT zero-padding

In gated mode, the gate applies only to frequency-domain spectrum/waterfall processing. The Channel Analyzer time-domain view and other continuous time-domain processing must continue to receive the complete IQ stream.

This creates two processing branches:

| Branch | Gate behavior | Display/result |
|---|---|---|
| Time domain | No gate filtering | Complete IQ signal remains visible in the scope/time view |
| Frequency domain | Apply periodic gate | Spectrum/waterfall contains only in-gate samples |

The frequency-domain gated FFT branch processes a periodic frame buffer:

1. Split each timestamped I/Q packet into individual FPGA-timestamped samples.
2. For each sample, calculate `elapsed = Tsample - T0` and `phase = elapsed mod Neff`.
3. If the sample lies outside `[GateDelayUs, GateDelayUs + GateLengthUs)`, discard it completely and do not append or increment the gated FFT buffer.
4. If the sample lies inside the gate window, append it to the gated FFT input buffer.
5. Because the gated sample count is smaller than the normal continuous stream, keep the existing Channel Analyzer FFT input length `N` unchanged.
6. Append retained in-gate I/Q samples to the fixed-size gated FFT input in receive order.
7. If `N` in-gate samples are collected before the gate closes, process one fixed-size FFT block and start the next block.
8. If the gate closes before `N` in-gate samples are collected, append zero I/Q samples until exactly `N` positions are present, then process the block.
9. If one or more in-gate packets arrive with an overrun, leave missing in-gate positions zero-padded rather than fabricating IQ samples.
10. Build and process the FFT using exactly `N` inputs; do not change the FFT length.

```text
Radio frame:

Outside gate   | Gate open | Outside gate
IQ sample stream:
[IQ][IQ][IQ]  [IQ][IQ]   [IQ][IQ][IQ]

Gated FFT input:
[IQ][IQ]  [0][0][0]...[0]  (fixed length N)
```

The exact outside-gate positions are discarded before FFT assembly. Zero-padding is used only to restore the existing fixed FFT input size `N`; it is not used to synthesize IQ samples or keep out-of-gate IQ in the FFT. The FFT buffer therefore contains real I/Q only for in-gate samples, with all remaining positions set to `(I=0, Q=0)`.

| Gate state | I/Q treatment | FFT contribution |
|---|---|---|
| Inside gate | Forward original timestamped I/Q sample | Non-zero FFT input |
| Outside gate | Discard the I/Q sample completely | Do not consume an FFT buffer position |
| Fixed-length padding | Remaining FFT positions after gate samples are available | Write zero I/Q until the existing FFT size `N` is reached |
| Overrun | Use `meta.actual_count`; timestamp recovery; mark discontinuity | Missing/invalid gate samples remain zero-padded; valid metadata timestamps remain usable |
| Gate disabled | Existing normal sample path | No timestamp gate or zero-padding |

When gate filtering is enabled, the time-domain scope must not consume the filtered FFT input. It must be fed from the unfiltered decimated/channelized IQ stream. Only the spectrum/waterfall or other explicitly frequency-domain FFT path receives discarded/retained and zero-padded gated data.

The implementation should not use host packet count or wall-clock time to locate these positions. Packet `meta.timestamp`, `sample_index`, effective period, gate delay, and gate length are the source of truth.

The existing FFT input length `N` must remain unchanged regardless of gate length. In particular:

- Apply the gate after bladeRF Rx timestamp metadata has been mapped through any bladeRF/channel decimation.
- Calculate gate membership using effective FPGA timestamps.
- Discard out-of-gate samples before they enter the FFT accumulation buffer.
- Append in-gate samples to the existing fixed-size FFT buffer in receive order.
- If the gate produces fewer than `N` samples before the FFT frame is released, append zero I/Q samples until exactly `N` inputs are present.
- Preserve gate/FFT timing and phase continuity across USB overrun packets.

### Gate length

The R&S Spectrum Rider FPH datasheet specifies a gate length range of **1 us to 100 s**, with 1 us minimum resolution. The R&S PR200 application note for LTE TDD gating recommends a period of 10 ms and a gate length of approximately one LTE subframe, 1 ms. The 1 ms value is a practical LTE example, not stated as a PR200 minimum.

| Instrument/workflow | Gate guidance | Interpretation for SDRangel |
|---|---|---|
| R&S Spectrum Rider FPH | Minimum configured gate length: 1 us | Set the SDRangel default/UI minimum to 1 us |
| R&S PR200 LTE TDD gated spectrum | 10 ms period and approximately 1 ms gate length | Recommended starting LTE DL/UL inspection window |
| bladeRF 2.0 A4 | At 61.44 MS/s, one FPGA sample is approximately 16.276 ns | The UI 1 us minimum is feasible; actual resolution should be reported in FPGA ticks or nearest integer sample |

The practical minimum for initial testing should be **1 us**. A 1 us gate contains approximately 61 FPGA ticks at 61.44 MS/s. The implementation should document the rounded result because 61.44 ticks/us is not an integer.

---

## 7. Overrun and USB drop behavior

The gate must never be implemented by counting all delivered samples and assuming that count equals FPGA time.

For every metadata block:

1. Check `meta.status & BLADERF_META_STATUS_OVERRUN`.
2. If set, mark the packet discontinuity.
3. Use `meta.actual_count` as the valid contiguous sample count.
4. Do not read beyond `actual_count`.
5. Re-anchor sample timestamps from `meta.timestamp`.
6. Increment packet/overrun counters.
7. Preserve the gate phase modulo `N_eff`; because the FPGA timestamp is monotonic, recovered packets continue the correct phase.

The host should expose:

| Status | UI action |
|---|---|
| No overrun | Normal operation |
| Isolated overrun | Increment counter and show warning |
| Repeated overruns | Show a persistent warning: "Repeated RX overruns detected. Reduce the sampling rate." Optionally suggest increasing libbladeRF buffers/transfers or reducing USB/CPU load. |

In Gate Configuration and Gate Enabled, detect repeated overruns using a documented rolling-window threshold. As an initial tunable value, raise the warning after three overrun events within 10 seconds, and clear it after 30 seconds without an overrun. Count each reported overrun event once, retain the cumulative counter, and update a single warning rather than repeatedly opening dialogs. Do not change the sampling rate automatically; the user decides whether to reduce it. This warning is independent of the 1 PPS warning policy and must not alter Normal-mode behavior.

No overrun can make a sample from an old FPGA interval appear to belong to a later gate position; the packet timestamp itself prevents this.

---

## 8. Clock drift trim

The bladeRF on-board TCXO is not a network reference. When no external 10 MHz reference is present, drift between the bladeRF and the target system may accumulate.

### 8.1 Button-started automatic calibration without 1 PPS

Provide a **Calculate Drift Trim** button in Gate Configuration and Gate Enabled. When the signal-based method is selected, it analyzes the complete ungated, timestamped channel stream for a repeatable TDD feature; it must not use the already-gated FFT data. The operator sets the known period and positions the gate/markers near a stable recurring burst edge or other identifiable pattern. The algorithm tracks that same feature over many periods, unwraps phase, and fits its timestamp against frame number. This method estimates drift **relative to the received signal**, not absolute UTC.

For example, with a known 10 ms signal period and a nominal 61.44 MS/s sample rate, the nominal period is 614,400 FPGA ticks. If a valid fit gives a mean of 614,400.4608 ticks per period, then:

```text
driftPpb = (measuredTicksPerPeriod / nominalTicksPerPeriod - 1) * 1e9
         = +750 ppb
```

This sign convention matches `Neff = nominalTicks * (1 + driftPpb / 1e9)` in section 6. The estimate must use FPGA-sample timestamps, account for channelization/decimation and known latency, and reject dropped or discontinuous data, ambiguous repeating features, weak signals, and insufficient observation time. Derive and document actual confidence, range and duration criteria during implementation; do not silently clamp an out-of-range or low-confidence estimate. A stable detectable feature and an accurate known signal period are required. No algorithm can derive reliable relative drift from arbitrary featureless or changing I/Q.

### 8.2 Button-started automatic calibration with 1 PPS

Implement a selectable 1 PPS calibration method and its **Calculate Drift Trim** button workflow in the same release; only physical 1 PPS testing is deferred. Gather multiple validated PPS edge timestamps in the same FPGA sample-counter domain, account for missed pulses, and fit ticks against elapsed PPS intervals:

```text
measuredSampleRate = (lastPpsTick - firstPpsTick) / elapsedPpsSeconds
driftPpb = (measuredSampleRate / nominalSampleRate - 1) * 1e9
```

Here elapsed seconds come from the validated count of one-second PPS intervals, not host wall-clock timing. This estimates the receiver clock relative to the PPS source; accurate UTC alignment additionally requires a known UTC association and validated edge-to-sample timing. Preserve sufficient precision and reject inconsistent intervals or capture discontinuities.

**Implementation dependency:** ordinary `sync_rx` metadata timestamps samples, while the documented trigger API starts a stream on a trigger. Neither alone establishes a timestamp for *each subsequent* PPS edge. Investigate and implement a verified repeated-edge capture path in the same sample-clock domain, including any needed FPGA/firmware and host interface if the stock image cannot supply it. Do not equate trigger-fired status, host polling time, or first-packet time with repeated edge timestamps. The PPS calculation must report an explicit unavailable/error state if the required capture path is missing or its runtime checks fail; a mock implementation alone is not hardware readiness. Record physical accuracy separately as pending hardware validation.

### 8.3 Shared calibration behavior

- Offer signal-based and 1 PPS methods explicitly; do not silently substitute one for the other. The operator presses the same button to start the selected method. A missing PPS must not prevent use of signal-based calibration or generate a PPS warning unless External 1 PPS was explicitly selected under section 5.
- Display idle, running/progress, success, cancelled and error states, the method, estimate, observation duration and quality information. Allow cancellation and report unavailable or unreliable results clearly.
- On a valid in-range result, update the existing Drift Trim value and gate markers without discontinuously changing gate phase; retain manual editing. On failure, cancellation, timestamp discontinuity or input change, leave the prior trim unchanged and release calibration resources.
- Run calibration only in gate states, preserve the complete time-domain stream, and do not disrupt other RX/TX users or alter Normal-mode behavior. Test both methods with deterministic synthetic timestamped input, including positive/negative drift and failure cases; later validate 1 PPS using physical hardware.

---

## 9. Changes to SDRangel

### 9.1 BladeRF 2.0 source

Primary existing files:

- `plugins/samplesource/bladerf2input/bladerf2inputthread.cpp`
- `plugins/samplesource/bladerf2input/bladerf2inputthread.h`
- `plugins/samplesource/bladerf2input/bladerf2input.cpp`
- `plugins/samplesource/bladerf2input/bladerf2inputsettings.cpp/.h`
- `plugins/samplesource/bladerf2input/bladerf2inputgui.cpp/.ui`
- `plugins/samplesource/bladerf2input/bladerf2inputwebapiadapter.cpp/.h`

Required changes:

1. In Normal / Gate Disabled state, keep `BLADERF_FORMAT_SC16_Q11` and do not pass or process metadata.
2. Entering Gate Configuration or Gate Enabled replaces RX format with `BLADERF_FORMAT_SC16_Q11_META`.
3. In Gate Configuration or Gate Enabled, initialize `bladerf_metadata` and set the appropriate flags and timestamp before every `bladerf_sync_rx()`.
4. In Gate Configuration or Gate Enabled, stop reading at `meta.actual_count` and emit timestamp blocks and overrun events.
5. On entering Gate Configuration, detect PPS. In Automatic mode use 1 PPS-triggered RX if valid, otherwise use scheduled TCXO RX without warning. If External 1 PPS is explicitly selected, require J51-1 validation; warn and fall back to scheduled TCXO RX if unknown or invalid.
6. 10 MHz selection is independent: use external clock if selected and locked, otherwise use onboard TCXO.
7. Arm/disarm J51 trigger only for an active PPS anchor in Gate Configuration or Gate Enabled.
8. Gate Enabled additionally activates gated spectrum/waterfall FFT processing.
9. Leaving both gate states restores normal RX format, and disarms any gate trigger when the source stops or the state changes.
10. Preserve all existing decimation and MIMO behavior in both modes.
11. Implement the section 5.1 compile/link checks, startup checks, explicit error reporting, and safe Normal-mode recovery when scheduled RX is unavailable.
12. Check the selected hardware generation and device presence as in section 5.1 before either gate mode, without changing ordinary device enumeration or non-gated operation.
13. Implement and expose the verified repeated PPS-edge timestamp capture path required by section 8.2, or explicitly report its unavailability; do not infer repeated timestamps from trigger status.

MIMO Rx channel behavior must be checked explicitly. The first implementation should use RX1, then add RX2 parity.

### 9.2 Channel Analyzer

Primary existing files:

- `plugins/channelrx/chanalyzer/chanalyzerbaseband.cpp/.h`
- `plugins/channelrx/chanalyzer/chanalyzersink.cpp/.h`
- `plugins/channelrx/chanalyzer/chanalyzersettings.cpp/.h`
- `plugins/channelrx/chanalyzer/chanalyzergui.cpp/.ui`
- `plugins/channelrx/chanalyzer/chanalyzerwebapiadapter.cpp/.h`

Required changes:

1. Keep the existing normal feed and processing path unchanged in Normal / Gate Disabled state.
2. In Gate Configuration or Gate Enabled, add a timestamp-aware sample feed type or packet sidecar queue.
3. In both gate states, map packet metadata to source decimation/channelization output.
4. Implement the Gate State state machine: Normal, Gate Configuration, and Gate Enabled.
5. Keep the complete unfiltered decimated/channelized IQ stream available to time-domain scope and existing continuous time-domain processing in both gate states.
6. Gate Configuration must allow gate period/delay/length/drift settings and live alignment while leaving gated spectrum/waterfall output disabled.
7. In Gate Configuration and Gate Enabled, draw labeled Gate Delay and Gate Length vertical markers over the complete time-domain scope.
8. Gate Enabled discards out-of-gate I/Q samples only on the spectrum/waterfall FFT branch.
9. Gate Enabled places in-gate I/Q samples into the existing fixed-size FFT input buffer.
10. Gate Enabled appends zero I/Q samples until the existing FFT size `N` is reached, then runs spectrum/waterfall processing.
11. Add gate state, anchor, clock, gate status, and overrun counters to the UI.
12. Persist settings through the existing Channel Analyzer serialization while ensuring Normal is the default state.
13. Implement the button-driven signal and PPS drift calibration methods, status, cancellation, and safe application of a valid estimate as specified in section 8.

The frequency-domain gate must run after mapping packet timestamps but before spectrum/waterfall FFT accumulation. Existing Channel Analyzer code currently forwards all samples to `ChannelAnalyzerSink`; the scope/time-domain path must remain a separate complete-signal branch, while the FFT branch receives gated I/Q.

### 9.3 Shared timing data

Proposed new types:

```cpp
struct TimestampPacket
{
    quint64 fpgaTimestamp;
    quint32 validSamples;
    quint32 status;
};

struct TimestampedSampleVector
{
    SampleVector samples;
    QList<TimestampPacket> packets;
};

struct TimeGateSettings
{
    enum class GateState { Normal, GateConfiguration, GateEnabled };
    enum class AnchorMode { Scheduled, ExternalPps };
    enum class ClockSource { OnboardTcxo, External10MHz };

    GateState gateState;
    AnchorMode anchorMode;
    ClockSource clockSource;
    quint64 anchorTimestamp;
    quint64 nominalPeriodTicks;
    quint32 periodUs;
    quint32 gateDelayUs;
    quint32 gateLengthUs;
    qint32 driftPpb;
};
```

The exact base/sample classes should follow SDRangel naming and serialization conventions instead of introducing arbitrary Qt containers into lower-level DSP types.

---

## 10. UI and WebAPI plan

### 10.1 BladeRF source controls

| Control | Range/default | Layer |
|---|---|---|
| Anchor source | Automatic / Scheduled / External 1 PPS | BladeRF source |
| Clock source | Onboard TCXO / External 10 MHz | BladeRF source |
| Trigger status | Disarmed/Armed/Fired/Error | BladeRF source |
| Rx timestamp | 64-bit read-only display | BladeRF source |
| RX overrun count | Read-only | BladeRF source |
| Repeated RX overrun warning | Recommend reducing the sampling rate while repeated overruns are active | BladeRF source |
| 1 PPS validation warning | Read-only; shown only for explicitly selected External 1 PPS with unknown/invalid J51-1 status | BladeRF source |

### 10.2 Channel Analyzer controls

| Control | Range/default | Persistence |
|---|---|---|
| Gate state | Normal / Gate Configuration / Gate Enabled | Channel settings |
| Gate period | 1 us to 1 s; default 10 ms for LTE TDD | Channel settings |
| Gate delay | 0 to period - 1 us; default 1 ms | Channel settings |
| Gate length | 1 us to period; default 1 ms LTE starting point | Channel settings |
| Drift trim | -5000 to +5000 ppb; default 0 | Channel settings |
| Drift calibration method | Signal-based / 1 PPS | Channel settings |
| Calculate Drift Trim | Button: start the selected automatic method; allow cancellation and show progress/result/error | Action/status |
| Gate status | Inside / Outside / No timestamp | Read-only |
| In-gate sample count | Read-only | Report |

Display and edit period, delay and length in **milliseconds by default**, while allowing adjustments down to **1 us (0.001 ms)**. Use exact integer-microsecond settings or equivalent precise storage, convert display units without rounding away microsecond steps, and retain the established microsecond WebAPI fields. New/default settings use a 1 ms delay so its scope marker is separated from the frame start; preserve explicitly saved values, including zero, when loading existing settings. Validate that delay and length fit within the selected period rather than silently changing saved values.

### Channel Analyzer scope gate overlay

In **Gate Configuration** and **Gate Enabled**, draw two vertical markers on the Channel Analyzer scope/time-domain trace:

| Line | Meaning | Position |
|---|---|---|
| Gate Delay line | Start of the current gate window | `T0 + effective GateDelayUs` in the selected radio frame |
| Gate Length line | End of the gate window | `GateDelay line + effective GateLengthUs` |

The lines shall use distinct colors and labels and remain visible while the scope continues to show the complete ungated IQ signal:

```text
Complete time-domain scope:

|<------ frame / period ------>|
| burst / signal / burst       |
      | Gate Delay |========== Gate Length ==========|
                  start                            end
```

In Gate Configuration, the scope lines are interactive calibration aids:

- Moving Gate Delay moves the start line and the gate window.
- Changing Gate Length moves the end line.
- Drift Trim changes the effective frame/period timing, so the line positions update to show the drift-corrected gate rather than the nominal lines.
- T0 and the PPS/scheduled anchor determine the absolute or scheduled phase position of the marker pair.

In Gate Enabled, the markers remain visible with the same effective gate positions. They let the operator see how the selected gate and current Drift Trim align against the complete time-domain signal, while only spectrum/waterfall filtering discards out-of-gate samples.

The overlay lines shall be:

- Hidden in Normal / Gate Disabled state.
- Visible in Gate Configuration and Gate Enabled states.
- Updated immediately when Gate Period, Gate Delay, Gate Length, or Drift Trim changes.
- Rendered in the scope's time/frame units, labeled in milliseconds by default with microsecond precision.
- Optionally accompanied by text showing `Delay`, `Length`, and `Drift` values.

Example WebAPI conceptual fields:

```json
{
  "gateState": "gateConfiguration",
  "anchorMode": "externalPps",
  "clockSource": "external10MHz",
  "gatePeriodUs": 10000,
  "gateDelayUs": 1000,
  "gateLengthUs": 1000,
  "driftCalibrationMethod": "signal",
  "driftPpb": 750
}
```

The JSON names shown above are representative; define separate start/cancel actions and read-only progress/result/error status for calibration in the source OpenAPI specification. Final names must be added to `swagger/sdrangel/api/swagger/swagger.yaml` and Swagger generated code must not be manually edited.

---

## 11. Implementation sequence

### Phase 1: Metadata proof

- Modify bladeRF 2.0 RX thread to use metadata format.
- Print/log packet timestamp, actual count, and overrun status.
- Verify timestamp increment at 61.44 MS/s and normal decimated sample rates.
- Keep existing channel behavior unchanged.

**Exit criteria:** no gate is implemented, but packet timestamps and overrun recovery are proven.

### Phase 2: Host-side gate MVP

- Add timestamp sidecar into Channel Analyzer.
- Implement configurable period/delay/length gate for LTE TDD and other repeating TDD patterns.
- Implement the three-state Gate State control: Normal, Gate Configuration, and Gate Enabled.
- In Gate Configuration, start scheduled RX with TCXO when no validated 1 PPS is available.
- In Gate Configuration, start 1 PPS-triggered RX automatically when a validated 1 PPS is available.
- Add period, delay, length, and drift controls in Gate Configuration.
- Draw Gate Delay and Gate Length markers over the Channel Analyzer scope in Gate Configuration and Gate Enabled.
- Update marker positions live when period, delay, length, or drift trim changes.
- Default LTE period to 10 ms, gate delay to 1 ms and gate length to 1 ms; display milliseconds with 1 us adjustment.
- Set gate length minimum to 1 us.
- Add in-gate/out-of-gate UI status.
- Keep all I/Q samples in the time-domain scope/continuous view.
- On the spectrum/waterfall FFT branch, discard every out-of-gate I/Q sample.
- Build each gated FFT frame with in-gate I/Q samples followed by zero I/Q padding until the existing FFT size `N` is reached.
- Add a test covering gate opening, gate closing, and partial/overrun packets.

**Exit criteria:** a repeating LTE TDD test pattern can be isolated with less than one sample timing ambiguity.

### Phase 3: Trigger and clock controls

- Prepare all trigger and clock code in the MVP, but physical activation remains a later hardware-validation phase.
- Implement automatic source selection while entering Gate Configuration.
- Add source anchor mode and external 10 MHz clock mode with disabled/not-connected states.
- Implement `CLOCK_SELECT_ONBOARD` as the default and `CLOCK_SELECT_EXTERNAL` as a selectable implementation.
- Implement J51-1 trigger initialization, arm, fired-status query, and disarm.
- Arm J51-1 once.
- Capture and publish `T0` using a verified PPS edge-to-sample relationship; absolute UTC requires an external UTC association.
- Add disarm behavior before stopping Rx or changing anchor/clock configuration.
- Test trigger reconnect and stream restart.
- Ensure TCXO/scheduled-RX fallback remains available whenever external inputs are disconnected or rejected.

**Exit criteria:** restart produces repeatable gates in external 1 PPS mode.

### Phase 4: Drift and calibration

- Add manual Drift Trim control and a Calculate Drift Trim button to the MVP.
- Implement fixed-point or double effective-period phase.
- Implement signal-based automatic calculation without 1 PPS, using timestamped repeated IQ features and explicit quality/failure checks.
- Implement automatic 1 PPS drift calculation and its actual repeated-edge capture interface now, including necessary FPGA/firmware and host changes if the stock image cannot support it. Test against simulated edge timestamps; do not claim readiness without a real capture implementation.
- Keep the effective-period implementation independent of whether the source clock is onboard TCXO or external 10 MHz.
- Defer physical 1 PPS and 10 MHz hardware tests only; make capture unavailability and validation status explicit.

**Exit criteria:** both calibration methods and failure paths pass deterministic simulated-input tests, and known 750 ppb test drift remains aligned for at least 10 minutes. PPS hardware accuracy is recorded as pending until physically tested.

### Phase 5: robustness and polish

- Increase/drop stream buffer tuning.
- Add overrun graph/counter.
- Add RX1/RX2 MIMO parity.
- Add settings serialization and WebAPI.
- Add automated tests and release documentation.

### Phase 6: optional hardware correction

- Evaluate `bladerf_set_trim_dac()` or a custom FPGA timestamp phase accumulator.
- Only proceed if host drift compensation is insufficient. This optional correction is separate from any FPGA work required for PPS timestamp capture in Phase 4.
- Add a separate firmware build and validation plan; do not mix this with the MVP.

---

## 12. Test plan

| Test | Setup | Expected result |
|---|---|---|
| Normal state regression | Existing bladeRF source and Channel Analyzer features in Normal state | Original IQ format and processing work unchanged; no metadata/clock/PPS/gate overhead |
| Gate state transition | Normal -> Gate Configuration -> Gate Enabled -> Normal | Each state changes only the intended Rx/FFT behavior and restores normal operation on exit |
| Gate configuration without PPS | Enter Gate Configuration with TCXO and no PPS | Scheduled RX starts with metadata and live gate controls; gated FFT remains off |
| Gate configuration with PPS | Enter Gate Configuration with validated J51-1 PPS | 1 PPS-triggered RX starts with metadata; gated FFT remains off |
| PPS explicitly selected but unavailable | Enter Gate Configuration with External 1 PPS selected and no valid J51-1 pulse | PPS validation warning is shown; scheduled TCXO RX fallback remains usable |
| PPS absent without selection | Enter Gate Configuration in Automatic or Scheduled mode with no PPS | No PPS warning is shown; scheduled TCXO RX is used |
| Time-domain scope with gate enabled | LTE 10 ms period, 1 ms gate window | Scope/time view shows the complete IQ signal; gating is not applied to this branch |
| Scope Gate Delay line | Gate Configuration or Gate Enabled | Line is visible at the drift-corrected gate start and updates immediately when settings change |
| Scope Gate Length line | Gate Configuration or Gate Enabled | Line is visible at gate start plus effective gate length and updates immediately |
| Scope overlay hidden | Normal / Gate Disabled | Both gate marker lines are absent |
| Gate FFT fixed-size zero-padding | LTE 10 ms period, 1 ms gate window | Spectrum/waterfall out-of-gate I/Q is discarded; in-gate I/Q plus zero I/Q produces exactly the existing FFT size `N` |
| Packet crossing gate edge | Packet timestamps span gate open/close | Out-of-gate samples are discarded; exact boundary in-gate samples are retained |
| Overrun inside gate frame | Stall stream until libbladeRF reports overrun | Missing in-gate I/Q is replaced with zero I/Q until the fixed FFT size is reached; valid metadata timestamps remain usable |
| Metadata increment | Rx at 61.44 MS/s | Every packet timestamp is the exact first valid sample timestamp |
| Overrun recovery | Artificially stall host Rx thread | Gate phase recovers from next packet timestamp; no sequential count drift |
| Repeated overrun warning | Inject three overrun events within 10 seconds in a gate state | One persistent warning recommends reducing the sampling rate; the counter advances and the sampling rate is not changed automatically |
| Overrun warning recovery | After triggering the repeated-overrun warning, inject no overruns for 30 seconds | Repeated-overrun warning clears; cumulative counter remains available; Normal-mode behavior and PPS warning policy are unchanged |
| Scheduled RX | No PPS | Gate can be manually aligned and repeat for at least 10 minutes |
| No bladeRF connected | Request bladeRF gate configuration with no device detected | Explicit device-not-found error; gate does not start; no error is introduced merely by starting SDRangel |
| bladeRF 1 only | Request bladeRF gate configuration with an accessible `bladerf1` device | Explicit unsupported-hardware error; no gated stream or anchor is claimed |
| Selected bladeRF 2 | Select a `bladerf2` device, including in a mixed-device setup | Check the selected unit, not an arbitrary device; continue to capability/startup checks |
| Device discovery/open error | Inject a negative enumeration result, permission failure or device disappearance | Report the actual failure; do not misclassify it as an unsupported model or silently select another unit |
| bladeRF disconnect while gated | Disconnect the selected device during gated operation | Stop the gated stream, mark its timing anchor unavailable and report device loss |
| Scheduled API absent at build time | Build with a library or headers missing required metadata API | Normal plugin path remains available where feasible; requesting scheduled gating reports an explicit unavailable error, or an explicitly required feature fails CMake configuration |
| Scheduled startup failure | Inject unsupported, configuration, timestamp and RX errors independently | GUI/API report the failing operation and libbladeRF error; no scheduled anchor or Gate Enabled state is reported; attempted stream is cleaned up and Normal RX remains usable |
| Scheduled timestamp late or timeout | Inject `BLADERF_ERR_TIME_PAST` and a separate timeout | Each is reported distinctly, without falsely classifying either as a missing API; any retry is bounded and uses a fresh timestamp |
| Scheduled metadata integrity | Inject overrun or discontinuity during startup | Do not declare alignment valid from bad metadata; report and recover or fail without reading beyond `actual_count` |
| 1 PPS trigger | GPSDO or PPS source to J51 pin 1 | Stream starts on trigger and `T0` is captured once |
| External 10 MHz | 10 MHz at SMB/clock input | Clock source is reported external and PLL locks |
| 10 ms period | 61.44 MS/s | 614,400 nominal ticks per frame at 0 ppb |
| LTE gate | 10 ms period, 1 ms gate length | One LTE frame per cycle and one 1 ms subframe retained |
| Minimum gate | 1 us requested | Closest integer FPGA sample count at the configured ADC sample rate |
| 750 ppb drift | Set drift control | Effective period is 614,400.4608 ticks |
| TCXO-only startup | No 10 MHz and no PPS | Scheduled RX, manual trim and signal-based automatic calibration remain operational when a suitable signal is present |
| Default gate timing | Create new settings for LTE; inspect scope in a gate state | Period 10 ms, delay 1 ms and length 1 ms display in ms; delay marker is offset from frame start; 1 us changes round-trip exactly |
| Saved gate timing | Load previously saved delay, including zero | Stored value is retained rather than replaced by the new default |
| Signal-based auto trim | Inject timestamped periodic signal with +750 and -750 ppb drift; press Calculate Drift Trim | Correct signed estimates update trim and markers; ungated scope remains complete |
| Signal calibration failure/cancel | Inject a weak or ambiguous signal, timestamp gap, or cancel during measurement | Explicit failure/cancel status; previous trim remains unchanged |
| PPS auto trim, simulated | Inject repeated same-domain PPS timestamps with known positive and negative drift; press Calculate Drift Trim | Correct signed estimate and status; missed or invalid edges do not produce a false successful result |
| PPS capture unavailable | Request PPS calibration without a valid repeated-edge capture path | Explicit unavailable status, no fabricated estimate or trim change; signal-based calibration remains usable |
| PPS auto trim, physical later | Connect validated 1 PPS and compare captured edge intervals against an independent reference | Measure timestamp/correction accuracy and missed-edge behavior; record as pending until hardware is available |
| External 10 MHz, later | PPS absent | Scheduled RX/manual gate remains operational with external clock |
| External PPS, later | 10 MHz absent | Trigger mode starts only if PPS electrical timing is validated; show warning only if External 1 PPS was explicitly selected |
| Both inputs future-ready | 10 MHz + PPS connected later | Independent clock and anchor states activate without changing gate DSP |
| External input disconnected | 10 MHz/PPS lost during operation | Reconfigure safely to TCXO/scheduled RX; warn only if External 1 PPS remains explicitly selected and J51-1 cannot validate |
| MIMO RX1/RX2 | Both channels | Independent/paired timestamp behavior is validated |
| USB stress | CPU and USB load | Overrun counter and recovery behavior remain deterministic |

---

## 13. Acceptance criteria

The MVP is complete when:

1. BladeRF 2.0 metadata streaming works in the existing plugin.
2. Packet overrun discontinuities are detected and never corrupt gate alignment.
3. In Normal / Gate Disabled, bladeRF RX uses the original format and all existing decimation, MIMO, spectrum, scope, and channel behavior pass regression tests.
4. Successful entry to Gate Configuration starts metadata RX, and entering/exiting Gate Enabled alone does not alter the selected TCXO/scheduled or PPS anchor.
5. Gate Configuration uses scheduled TCXO RX when no validated 1 PPS is available and scheduled RX startup succeeds.
6. Gate Configuration uses 1 PPS-triggered RX when PPS is validated in Automatic mode or explicitly selected and validated.
7. A PPS warning is shown only when External 1 PPS is explicitly selected and J51-1 status is unknown or the pulse fails validation.
8. LTE TDD uses a 10 ms default period and supports a 1 ms starting gate length.
9. Gate length can be configured down to 1 us.
10. Time-domain scope/continuous I/Q remains complete and ungated.
11. Only spectrum/waterfall frequency-domain processing discards out-of-gate I/Q and zero-pads the gated FFT input to the existing fixed FFT size `N`.
12. The gate remains aligned across a host USB stall.
13. Manual Drift Trim supports -5000 to +5000 ppb.
14. The initial TCXO-only configuration works without 10 MHz or 1 PPS.
15. Settings serialize and are available through WebAPI.
16. RX1 and RX2 behavior is explicitly tested.
17. The bladeRF source plugin contains implemented 10 MHz clock-source and 1 PPS trigger configuration/disarm lifecycle code; physical validation is deferred until the inputs are available.
18. 10 MHz and 1 PPS may be enabled independently and never require changes to the Channel Analyzer timestamp/gate data path.
19. Missing or disconnected external inputs fall back safely to onboard TCXO plus scheduled RX; no 1 PPS warning is shown unless External 1 PPS was explicitly selected and validation fails.
20. Gate Configuration and Gate Enabled show live Gate Delay and Gate Length lines on the Channel Analyzer scope.
21. Gate marker positions reflect Drift Trim and update immediately; both marker lines are hidden in Normal state.
22. Missing scheduled-RX build support or runtime startup failures are reported explicitly, never represented as a successful scheduled anchor, and do not break Normal RX.
23. A requested bladeRF gate rejects an absent device, bladeRF 1, or unidentified/unsupported board with a clear error; bladeRF 2 continues to capability checks, and existing Normal and unrelated device behavior is unchanged.
24. Repeated RX overruns in gate states produce a warning recommending a lower sampling rate without automatically changing it.
25. Gate timing displays in milliseconds by default with 1 us adjustment; new settings default to 10 ms period, 1 ms delay and 1 ms length without overwriting existing saved values.
26. A user-operated button starts either signal-based or 1 PPS automatic drift calculation; successful results update the manual trim, while errors or cancellation preserve the prior value.
27. Both automatic methods and the actual PPS edge-capture path are implemented; synthetic tests cover both methods. Physical 1 PPS and 10 MHz validation remains pending until hardware is available.

---

## 14. Key assumptions

1. The Ubuntu 26.04 test environment is supported by `libbladerf2 0.2024.05-1build1` and `bladerf-fpga-hostedxa4 0.2024.05-1build1`.
2. The Ubuntu xA4 FPGA package provides hosted FPGA v0.14.0. This is newer than trigger capability FPGA v0.6.0 and therefore supports metadata timestamps and J51-1/mini_exp[1] RX triggering.
3. The selected libbladeRF build exposes `bladerf_trigger`, `bladerf_metadata`, `bladerf_get_timestamp()`, and clock selection.
4. LTE TDD is the first test target. It uses a configurable 10 ms radio-frame period, while the gate implementation remains usable for other TDD signals.
5. The radio frame period is known to the operator and may differ from the 1 PPS edge.
6. Initial operation does not require 10 MHz or 1 PPS.
7. Physical 1 PPS testing is deferred. Electrical compatibility and safe voltage levels must be confirmed before connecting the source.
8. J51 pin 1 input and common ground are required for any future 1 PPS mode.
9. The host provides USB 3.0 bandwidth and no other USB root-hub/device saturates the link.
10. Gate output is burst-shaped at the packet/sample boundary; +/- 1 sample is an accepted hardware timing tolerance.
11. External 10 MHz lock does not require custom FPGA changes.
12. The initial software may not have external hardware connected, but settings, functional calibration/capture, validation, lifecycle, and fallback code for 10 MHz and 1 PPS are included in the implementation.
13. The Gate State is separate from Gate Enabled: Normal is the default, Gate Configuration establishes scheduled/PPS timing, and Gate Enabled activates spectrum/waterfall filtering.

---

## 15. Decisions and remaining questions

### Resolved decisions

| Topic | Decision |
|---|---|
| Initial radio protocol | LTE TDD for testing |
| Other TDD signals | Supported through configurable period/delay/length after LTE validation |
| Default LTE period | 10 ms |
| Gate timing display | Milliseconds by default, adjustable in 1 us increments |
| Default gate delay and length | 1 ms each for new settings |
| Minimum gate length | 1 us, matching R&S Spectrum Rider FPH product guidance |
| Out-of-gate samples | Discarded completely; only zero I/Q padding is used when needed to retain the existing FFT size |
| Gate operating state | Normal / Gate Configuration / Gate Enabled |
| Gate disabled behavior | Existing bladeRF format, channel processing, and SDRangel functionality remain unchanged |
| Gate configuration behavior | BladeRF metadata and scheduled/PPS anchor are active; gate output remains disabled while parameters are adjusted |
| Gate enabled behavior | BladeRF metadata and selected anchor remain active; Channel Analyzer spectrum/waterfall gate filtering is activated |
| Time-domain display | Complete ungated IQ is preserved for scope/continuous time-domain processing |
| Frequency-domain display | Spectrum/waterfall apply gate filtering and fixed-size FFT zero-padding |
| Scope gate overlays | Gate Configuration and Gate Enabled show drift-corrected Gate Delay and Gate Length lines; Normal hides both |
| 1 PPS purpose | Absolute UTC alignment after UTC association and hardware validation; radio-frame alignment requires the appropriate phase reference |
| Initial clocking | On-board TCXO/VCTCXO only; no 10 MHz input |
| Initial trigger | No 1 PPS input |
| Drift methods | Manual trim and button-started automatic calculation from a repeating signal or validated 1 PPS timestamps |
| Deferred work | Physical 1 PPS and 10 MHz hardware tests; implementations are required now |
| External hardware readiness | 10 MHz and 1 PPS settings/APIs/lifecycle implemented and dormant; TCXO/scheduled-RX fallback is default |
| 1 PPS warning policy | No warning when PPS is absent or not selected; warn only for explicitly selected External 1 PPS when J51-1 status is unknown or the signal fails validation |
| Test platform | Ubuntu 26.04 64-bit, `libbladerf2 0.2024.05-1build1` |
| xA4 FPGA on Ubuntu | `bladerf-fpga-hostedxa4 0.2024.05-1build1`, downloading hostedxA4 FPGA v0.14.0 |
| PPS/frame phase relationship | Not significant to MVP gate configuration; the operator supplies the gate delay/length directly |

### Remaining hardware question

1. When 1 PPS hardware is added, is J51 pin 1 exposed and electrically compatible with the selected PPS source?
2. Which verified bladeRF FPGA/firmware and host interface can capture every required PPS edge in the RX sample timestamp domain, and what timing accuracy does it achieve? Resolve and implement this now; verify actual hardware performance later.

---

## 16. References

### Attached project plans

- `AiChatDoc/Complete_Technical_Plan_Time_Gated_Spectrum.pdf`
- `AiChatDoc/Updated_Plan_Time_Gated_Spectrum_1PPS.pdf`

### bladeRF hardware and libbladeRF

- Nuand bladeRF 2.0 micro product page: <https://www.nuand.com/bladerf-2-0-micro/>
- Ubuntu 26.04 `libbladerf2` package: <https://packages.ubuntu.com/resolute/libbladerf2>
- Ubuntu 26.04 `libbladerf-dev` package: <https://packages.ubuntu.com/resolute/libbladerf-dev>
- Ubuntu 26.04 `bladerf-fpga-hostedxa4` package: <https://packages.ubuntu.com/resolute/bladerf-fpga-hostedxa4>
- Ubuntu hosted xA4 package downloads and verifies: <https://www.nuand.com/fpga/v0.14.0/hostedxA4.rbf>
- libbladeRF metadata structure: <https://www.nuand.com/libbladeRF-doc/v2.6.0/structbladerf__metadata.html>
- libbladeRF RX with metadata: <https://www.nuand.com/libbladeRF-doc/v2.6.0/sync_rx_meta.html>
- Nuand 2024.05 scheduled metadata RX example: <https://github.com/Nuand/bladeRF/blob/2024.05/host/libraries/libbladeRF/doc/examples/sync_rx_meta.c>
- Nuand 2024.05 device enumeration and board identification API: <https://github.com/Nuand/bladeRF/blob/2024.05/host/libraries/libbladeRF/include/libbladeRF.h>
- Nuand 2024.05 synchronous stream implementation and `BLADERF_ERR_TIME_PAST` handling: <https://github.com/Nuand/bladeRF/blob/2024.05/host/libraries/libbladeRF/src/streaming/sync.c>
- libbladeRF trigger documentation: <https://www.nuand.com/bladeRF-doc/libbladeRF/v2.6.0/group___f_n___t_r_i_g.html>
- libbladeRF clock input selection: <https://www.nuand.com/bladeRF-doc/libbladeRF/v2.6.0/group___f_n___b_l_a_d_e_r_f2___l_o_w___l_e_v_e_l___c_l_o_c_k___b_u_f_f_e_r___s_e_l_e_c_t.html>
- Nuand bladeRF 2.0 VCTCXO calibration: <https://www.nuand.com/bladerf-2-0-micro-manual-calibration/>
- Taming the bladeRF VCTCXO: <https://github.com/Nuand/bladeRF/wiki/Taming-Your-VCTCXO>
- libbladeRF source repository: <https://github.com/Nuand/bladeRF>

### R&S gated-spectrum references

- R&S PR200 LTE TDD gated-spectrum application: <https://www.rohde-schwarz.com/us/applications/interference-hunting-in-tdd-networks-gated-spectrum-method_56279-771264.html>
- R&S PR200 LTE TDD gated-spectrum PDF: <https://cdn.rohde-schwarz.com/pws/dl_downloads/dl_application/pdfs/Interference-hunting-in-TDD-networks_Gated_ac_en_3608-3632-92_v0100.pdf>
- R&S Spectrum Rider FPH datasheet: <https://www.meilhaus.de/cosmoshop/default/articleMedia/fph/en/Datasheet_Rohde&Schwarz_FPH-SpectrumRider-FPH_en.pdf>
- R&S Spectrum Rider FPH gate specifications: <https://www.datatec.eu/media/2b/95/a9/1758136782/Rohde_Schwarz-1321.1111.02-DB-1_DE_(2).pdf>

### SDRangel repository integration points

- BladeRF 2.0 RX readme: `plugins/samplesource/bladerf2input/readme.md`
- BladeRF 2.0 RX thread: `plugins/samplesource/bladerf2input/bladerf2inputthread.cpp`
- BladeRF 2.0 RX device: `plugins/samplesource/bladerf2input/bladerf2input.cpp`
- BladeRF 2.0 device enumeration and board-name filter: `devices/bladerf2/devicebladerf2.cpp`
- BladeRF 2.0 MIMO plugin: `plugins/samplemimo/bladerf2mimo/`
- BladeRF 2.0 MIMO thread: `plugins/samplemimo/bladerf2mimo/bladerf2mithread.cpp`
- Channel Analyzer baseband: `plugins/channelrx/chanalyzer/chanalyzerbaseband.cpp`
- Channel Analyzer sink: `plugins/channelrx/chanalyzer/chanalyzersink.cpp`
- Channel Analyzer settings: `plugins/channelrx/chanalyzer/chanalyzersettings.cpp`
- CMake bladeRF enablement: `CMakeLists.txt`
- bladeRF dependency preset: `CMakePresets.json`
- OpenAPI source: `swagger/sdrangel/api/swagger/swagger.yaml`

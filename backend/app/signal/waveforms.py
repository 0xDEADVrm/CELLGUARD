"""Synthetic complex-baseband (IQ) waveform generation with known ground truth.

Used for (a) demonstrations and (b) validating the spectrum estimators against
known answers (tone frequency, tone power, noise density, channel duty cycle).
Power convention: sample power E|x|^2 in "full-scale" units (dBFS). A complex
tone A*exp(j2πft) has power A^2.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np


@dataclass
class ToneSpec:
    freq_offset_hz: float
    power_dbfs: float
    phase_rad: float = 0.0


@dataclass
class BandSpec:
    """Band-limited (OFDM-like) occupied channel, optionally bursty (duty cycle)."""
    center_offset_hz: float
    bandwidth_hz: float
    power_dbfs: float
    duty_cycle: float = 1.0
    burst_period_s: float = 0.01


@dataclass
class WaveformSpec:
    sample_rate_hz: float = 1.92e6
    num_samples: int = 2**16
    center_frequency_hz: float = 1842.5e6
    noise_power_dbfs: float = -60.0  # total noise power across the sample bandwidth
    tones: list[ToneSpec] = field(default_factory=list)
    bands: list[BandSpec] = field(default_factory=list)
    seed: int = 1


def _bandlimited_noise(rng, n, fs, center, bw, power_lin):
    """White complex Gaussian filtered by an ideal brick-wall in the frequency domain."""
    spec = (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    freqs = np.fft.fftfreq(n, 1 / fs)
    mask = np.abs(freqs - center) <= bw / 2
    spec[~mask] = 0
    x = np.fft.ifft(spec)
    p = np.mean(np.abs(x) ** 2)
    return x * np.sqrt(power_lin / p) if p > 0 else x


def generate(spec: WaveformSpec) -> tuple[np.ndarray, dict]:
    rng = np.random.default_rng(spec.seed)
    n, fs = spec.num_samples, spec.sample_rate_hz
    t = np.arange(n) / fs
    noise_lin = 10 ** (spec.noise_power_dbfs / 10)
    x = np.sqrt(noise_lin / 2) * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    for tone in spec.tones:
        a = np.sqrt(10 ** (tone.power_dbfs / 10))
        x = x + a * np.exp(1j * (2 * np.pi * tone.freq_offset_hz * t + tone.phase_rad))
    burst_masks = []
    for b in spec.bands:
        sig = _bandlimited_noise(rng, n, fs, b.center_offset_hz, b.bandwidth_hz, 10 ** (b.power_dbfs / 10))
        if b.duty_cycle < 1.0:
            on = ((t % b.burst_period_s) < b.duty_cycle * b.burst_period_s)
            sig = sig * on
            burst_masks.append(float(on.mean()))
        else:
            burst_masks.append(1.0)
        x = x + sig
    truth = {
        "sample_rate_hz": fs, "num_samples": n, "center_frequency_hz": spec.center_frequency_hz,
        "noise_power_dbfs": spec.noise_power_dbfs,
        "noise_density_dbfs_per_hz": spec.noise_power_dbfs - 10 * np.log10(fs),
        "tones": [asdict(t_) for t_ in spec.tones],
        "bands": [dict(asdict(b), realized_duty_cycle=d) for b, d in zip(spec.bands, burst_masks, strict=True)],
        "seed": spec.seed,
    }
    return x.astype(np.complex64), truth


def preset(name: str, seed: int = 1) -> WaveformSpec:
    """Named synthetic scenarios used by the UI and the validation suite."""
    fs = 1.92e6
    if name == "clean_lte_1p4":
        return WaveformSpec(fs, 2**16, 1842.5e6, -70.0, [],
                            [BandSpec(0.0, 1.08e6, -40.0)], seed)
    if name == "two_tones":
        return WaveformSpec(fs, 2**16, 1842.5e6, -60.0,
                            [ToneSpec(150_000.0, -20.0), ToneSpec(-412_345.6, -30.0)], [], seed)
    if name == "narrowband_spur":
        return WaveformSpec(fs, 2**16, 1842.5e6, -70.0, [ToneSpec(301_250.0, -35.0)],
                            [BandSpec(0.0, 1.08e6, -40.0)], seed)
    if name == "bursty_channel":
        return WaveformSpec(fs, 2**17, 1842.5e6, -70.0, [],
                            [BandSpec(-500_000.0, 200_000.0, -35.0, duty_cycle=0.3, burst_period_s=0.004),
                             BandSpec(450_000.0, 200_000.0, -38.0)], seed)
    if name == "wideband_noise_rise":
        # Synthetic degradation: raised in-band noise (no transmission involved; pure math).
        return WaveformSpec(fs, 2**16, 1842.5e6, -48.0, [], [BandSpec(0.0, 1.08e6, -40.0)], seed)
    raise ValueError(f"unknown preset {name}")


PRESETS = ["clean_lte_1p4", "two_tones", "narrowband_spur", "bursty_channel", "wideband_noise_rise"]

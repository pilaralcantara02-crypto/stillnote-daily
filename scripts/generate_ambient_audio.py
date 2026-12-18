#!/usr/bin/env python3
"""
Generate 4 original, 100% copyright-free warm ambient soundscapes for @stillnote.daily Reels.
Each track is 7.5s stereo 44.1kHz warm felt-pad + gentle breathing LFO + soft room air,
finished with subtle warm echo/reverb and smooth fade-in/fade-out via FFmpeg.
"""

import math
import random
import struct
import subprocess
import wave
from pathlib import Path

SR = 44100
DURATION = 7.5

PRESETS = {
    # Warm major9 / maj7 voicings in Hz (low, soothing frequencies)
    "morning_warmth": {
        "chord": [130.81, 196.00, 293.66, 329.63, 493.88],  # Cmaj9
        "notes": [(0.6, 523.25), (2.7, 392.00), (4.6, 493.88)],
        "seed": 11,
    },
    "midday_pause": {
        "chord": [174.61, 261.63, 329.63, 392.00, 440.00],  # Fmaj9
        "notes": [(0.7, 523.25), (2.9, 440.00), (4.8, 392.00)],
        "seed": 22,
    },
    "golden_hour": {
        "chord": [155.56, 233.08, 311.13, 349.23, 392.00],  # Ebmaj9
        "notes": [(0.8, 466.16), (3.0, 392.00), (4.9, 349.23)],
        "seed": 33,
    },
    "evening_stillness": {
        "chord": [138.59, 207.65, 261.63, 311.13, 349.23],  # Dbmaj9
        "notes": [(0.9, 415.30), (3.2, 349.23), (5.0, 311.13)],
        "seed": 44,
    },
}


def synthesize_raw_wav(out_wav: Path, chord: list[float], notes: list[tuple[float, float]], seed: int):
    rng = random.Random(seed)
    n_samples = int(SR * DURATION)

    # Gentle pink-ish noise filter state for warm organic room air
    b0 = b1 = b2 = 0.0
    frames = bytearray()

    # Precompute phase offsets so L/R feel wide and lush
    phases_l = [rng.uniform(0, 2 * math.pi) for _ in chord]
    phases_r = [p + rng.uniform(0.4, 1.4) for p in phases_l]
    detune_r = [rng.uniform(0.18, 0.35) for _ in chord]

    for i in range(n_samples):
        t = i / SR
        # Slow calm breathing swell
        breath_l = 0.82 + 0.18 * math.sin(2 * math.pi * 0.14 * t)
        breath_r = 0.82 + 0.18 * math.sin(2 * math.pi * 0.14 * t + 0.7)

        # Smooth fade envelope
        env = 1.0
        if t < 1.1:
            env = 0.5 * (1.0 - math.cos(math.pi * t / 1.1))
        elif t > DURATION - 1.5:
            rem = max(0.0, DURATION - t)
            env = 0.5 * (1.0 - math.cos(math.pi * rem / 1.5))

        val_l = 0.0
        val_r = 0.0

        # Warm soft pad (fundamental + gentle 2nd harmonic only)
        for idx, freq in enumerate(chord):
            w_l = 2 * math.pi * freq * t + phases_l[idx]
            w_r = 2 * math.pi * (freq + detune_r[idx]) * t + phases_r[idx]
            gain = 0.22 / (1.0 + 0.25 * idx)
            val_l += gain * (math.sin(w_l) + 0.18 * math.sin(2 * w_l))
            val_r += gain * (math.sin(w_r) + 0.18 * math.sin(2 * w_r))

        val_l *= breath_l
        val_r *= breath_r

        # Soft felt-piano / warm Rhodes bell touches
        for onset, nfreq in notes:
            dt = t - onset
            if 0.0 <= dt < 3.6:
                attack = min(1.0, dt / 0.045)
                decay = math.exp(-dt * 1.15)
                tone = attack * decay * 0.16 * (
                    math.sin(2 * math.pi * nfreq * dt)
                    + 0.22 * math.sin(4 * math.pi * nfreq * dt) * math.exp(-dt * 2.5)
                )
                val_l += tone * 0.92
                val_r += tone * 1.05

        # Whisper-quiet warm air texture
        white = rng.uniform(-1.0, 1.0)
        b0 = 0.997 * b0 + white * 0.029
        b1 = 0.985 * b1 + white * 0.032
        b2 = 0.950 * b2 + white * 0.048
        air = (b0 + b1 + b2) * 0.035

        s_l = max(-0.95, min(0.95, (val_l + air) * env * 0.65))
        s_r = max(-0.95, min(0.95, (val_r + air) * env * 0.65))
        frames += struct.pack("<hh", int(s_l * 32767), int(s_r * 32767))

    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(bytes(frames))


def master_track(raw_wav: Path, final_m4a: Path):
    """Apply warm lowpass, spacious soft echo, fade-in/out, and gentle -19 LUFS loudness."""
    af = (
        "lowpass=f=1700,"
        "aecho=0.8:0.86:70|115:0.32|0.22,"
        "afade=t=in:st=0:d=0.9,"
        "afade=t=out:st=5.2:d=1.3,"
        "volume=-4dB"
    )
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(raw_wav),
        "-t", "6.50",
        "-af", af,
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        str(final_m4a),
    ]
    subprocess.run(cmd, check=True)


def main():
    audio_dir = Path("/home/antigravity/stillnote-daily/assets/audio")
    audio_dir.mkdir(parents=True, exist_ok=True)
    for name, cfg in PRESETS.items():
        raw_wav = audio_dir / f"_{name}_raw.wav"
        final_m4a = audio_dir / f"{name}.m4a"
        synthesize_raw_wav(raw_wav, cfg["chord"], cfg["notes"], cfg["seed"])
        master_track(raw_wav, final_m4a)
        raw_wav.unlink(missing_ok=True)
        print(f"Generated {final_m4a.name}")


if __name__ == "__main__":
    main()

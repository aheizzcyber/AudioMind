import hashlib
import math
from pathlib import Path
import wave

import numpy as np
import pytest
import torch
from pydantic import ValidationError

from backend.app.audio_dsp import AudioError, Params, analyze, decode, resample
from backend.app.audio_store import storage_path
from backend.app.settings import Settings
from uuid import uuid4


def write_wave(path: Path, data: np.ndarray, rate=16000) -> None:
    with wave.open(str(path), "wb") as file:
        file.setparams((data.shape[1], 2, rate, 0, "NONE", "not compressed"))
        file.writeframes(np.round(data * 32767).astype("<i2").tobytes())


def test_tone_and_chart_axes(tmp_path):
    torch.set_num_threads(2)
    path = tmp_path / "tone"
    signal = .5 * np.sin(np.arange(160000) * 2 * np.pi * 440 / 16000)
    write_wave(path, signal[:, None])
    pcm, info = decode(path, 60)
    result, artifacts = analyze(pcm, info, Params())
    assert info["format"] == "wav" and info["duration_seconds"] == 10
    assert result["waveform"]["shape"] == [1, 160000]
    assert result["stft"]["shape"] == [1, 513, 626]
    assert result["mel"]["shape"] == [1, 64, 626]
    assert result["stft"]["frequency_step_hz"] == 15.625
    assert result["stft"]["hop_seconds"] == .016
    assert result["statistics"]["peak_frequency_hz"] == pytest.approx(440, abs=15.625)
    assert result["statistics"]["rms"] == pytest.approx(.5 / math.sqrt(2), abs=.0002)
    wave_data = artifacts["wave"]
    assert wave_data["min"][0] == pytest.approx(pcm[:160, 0].min())
    assert wave_data["max"][0] == pytest.approx(pcm[:160, 0].max())
    stft = artifacts["stft"]
    assert stft["y"][-1] == 8000
    direct = torch.stft(torch.from_numpy(pcm[:, 0]), 1024, 256, window=torch.hann_window(1024),
                        center=True, pad_mode="constant", return_complex=True).abs().square()
    freq_index = round(stft["y"][10] / 15.625)
    frame_index = round(stft["x_seconds"][10] / .016)
    expected = max(-80, 10 * math.log10(float(direct[freq_index, frame_index] / direct.max())))
    assert stft["values"][10][10] == pytest.approx(expected, abs=.001)
    assert artifacts["mel"]["y_unit"] == "Mel bin"


def test_silence_extreme_short_and_stereo(tmp_path):
    path = tmp_path / "not-by-name.mp3"
    write_wave(path, np.zeros((3, 2)), 8000)
    pcm, info = decode(path, 60)
    result, artifacts = analyze(pcm, info, Params(n_fft=512, hop_length=128, n_mels=32))
    assert info["channels"] == 2 and info["format"] == "wav"
    assert result["preprocess"]["num_samples"] == 6
    assert result["stft"]["shape"] == [1, 257, 1]
    assert result["statistics"] == {"rms": 0, "peak_amplitude": 0, "peak_frequency_hz": None}
    for kind in ("stft", "mel"):
        assert np.all(np.array(artifacts[kind]["values"]) == -80)


def test_resampling_avoids_high_frequency_alias():
    source = torch.arange(48000) / 48000
    converted = resample(torch.sin(2 * torch.pi * 11000 * source), 48000, 16000)
    assert converted.numel() == 16000
    assert converted[100:-100].square().mean().sqrt() < .015


def test_invalid_params_corrupt_audio_and_limits(tmp_path):
    with pytest.raises(ValidationError):
        Params(n_fft=512, win_length=128, hop_length=512)
    with pytest.raises(ValidationError):
        Params(mono=False)
    path = tmp_path / "private.wav"
    write_wave(path, np.zeros((8001, 1)), 8000)
    with pytest.raises(AudioError, match="不能超过") as longer:
        decode(path, 1)
    assert longer.value.code == "AUDIO_TOO_LONG"
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(AudioError) as corrupt:
        decode(path, 60)
    assert corrupt.value.status == 415
    write_wave(path, np.zeros((100, 1)), 8000)
    path.write_bytes(path.read_bytes() + b"extra bytes outside RIFF")
    with pytest.raises(AudioError) as appended:
        decode(path, 60)
    assert appended.value.status == 415


def test_storage_ignores_client_paths(tmp_path):
    settings = Settings(private_audio_root=tmp_path)
    owner, key = str(uuid4()), str(uuid4())
    assert storage_path(settings, owner, key) == tmp_path / owner / (key + ".audio")
    with pytest.raises(ValueError):
        storage_path(settings, owner, "../../another-user.wav")


@pytest.mark.parametrize("rate,frames,frequencies,stereo,peak", [
    pytest.param(16000, 160000, (440,), False, 440, id="10s-440"),
    pytest.param(16000, 16000, (300, 900), False, 300, id="two-tones"),
    pytest.param(16000, 16000, (), False, None, id="silence"),
    pytest.param(8000, 3, (), True, None, id="very-short-stereo"),
    pytest.param(8000, 8000, (200,), False, 200, id="8k"),
    pytest.param(11025, 11025, (500,), False, 500, id="11k"),
    pytest.param(22050, 22050, (600,), True, 600, id="22k-stereo"),
    pytest.param(32000, 32000, (800,), False, 800, id="32k"),
    pytest.param(44100, 44100, (1000,), True, 1000, id="44k-stereo"),
    pytest.param(48000, 48000, (2000,), False, 2000, id="48k"),
    pytest.param(96000, 96000, (3000,), True, 3000, id="96k-stereo"),
    pytest.param(16000, 960000, (100,), False, 100, id="60s-limit"),
    pytest.param(16000, 32, (), False, None, id="32-samples"),
    pytest.param(16000, 8000, (5000, 6000), True, 5000, id="high-band-two-tones"),
])
def test_synthetic_file_matrix(tmp_path, rate, frames, frequencies, stereo, peak):
    path = tmp_path / "fixture.wav"
    time = np.arange(frames) / rate
    signal = np.zeros(frames)
    for index, frequency in enumerate(frequencies):
        signal += .6 / (index + 1) * np.sin(2 * np.pi * frequency * time)
    pcm_input = np.column_stack((signal, signal * .4)) if stereo else signal[:, None]
    write_wave(path, pcm_input, rate)
    print(f"synthetic {hashlib.sha256(path.read_bytes()).hexdigest()} {rate} Hz "
          f"{pcm_input.shape[1]} ch {frames / rate:.6f} s expected peak={peak}")
    pcm, info = decode(path, 60)
    result, diagrams = analyze(pcm, info, Params())
    count = math.ceil(frames * 16000 / rate)
    assert result["stft"]["shape"] == [1, 513, 1 + count // 256]
    assert result["mel"]["shape"] == [1, 64, 1 + count // 256]
    assert result["preprocess"]["num_samples"] == count
    observed = result["statistics"]["peak_frequency_hz"]
    if peak is None:
        assert observed is None
    else:
        assert observed == pytest.approx(peak, abs=15.625)
    for kind in ("stft", "mel"):
        assert np.isfinite(diagrams[kind]["values"]).all()

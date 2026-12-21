"""本地解码与频谱计算；持久化之前在这一层收敛资源与数值范围。"""
from __future__ import annotations

import math
from pathlib import Path
import json
import shutil
import subprocess
from typing import Literal
import wave

from pydantic import BaseModel, ConfigDict, Field, model_validator

ALGORITHM = "torch-hann-power-htk-v1"
DB_FLOOR = -80.0
EPSILON = 1e-12


class AudioError(ValueError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_sample_rate: Literal[16000, 22050, 44100] = 16000
    mono: Literal[True] = True
    n_fft: Literal[512, 1024, 2048] = 1024
    win_length: int | None = Field(default=None, ge=128, le=2048)
    hop_length: Literal[128, 256, 512] = 256
    n_mels: Literal[32, 64, 128] = 64
    window: Literal["hann"] = "hann"
    center: Literal[True] = True

    @model_validator(mode="after")
    def valid_window(self) -> Params:
        if self.win_length is None:
            self.win_length = self.n_fft
        if not self.hop_length <= self.win_length <= self.n_fft:
            raise ValueError("参数必须满足 hop ≤ win ≤ FFT")
        return self


def unsupported() -> AudioError:
    return AudioError(415, "UNSUPPORTED_MEDIA", "只支持可完整解码的 PCM WAV 或 MP3 文件")


def validate_dimensions(rate: int, channels: int, frames: int, max_seconds: int) -> None:
    if not 8000 <= rate <= 96000 or channels not in (1, 2) or frames < 1:
        raise unsupported()
    if frames > rate * max_seconds:
        raise AudioError(422, "AUDIO_TOO_LONG", f"音频不能超过 {max_seconds} 秒")


def tool_output(command: list[str]) -> bytes:
    try:
        return subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (FileNotFoundError, PermissionError) as exc:
        raise AudioError(503, "DECODER_UNAVAILABLE", "MP3 解码器不可用") from exc
    except subprocess.TimeoutExpired as exc:
        raise AudioError(422, "DECODE_TIMEOUT", "音频解码超时") from exc
    except subprocess.CalledProcessError as exc:
        raise unsupported() from exc


def decode(path: Path, max_seconds: int, ffmpeg_path: str = ""):
    import numpy as np

    with path.open("rb") as source:
        header = source.read(12)
    if header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        kind = "wav"
        if int.from_bytes(header[4:8], "little") + 8 != path.stat().st_size:
            raise unsupported()
        try:
            with wave.open(str(path), "rb") as source:
                rate, channels, frames = source.getframerate(), source.getnchannels(), source.getnframes()
                validate_dimensions(rate, channels, frames, max_seconds)
                width = source.getsampwidth()
                # 多读一个采样帧，用于发现 data 块非整帧尾部。
                raw = source.readframes(frames + 1)
                if width not in (1, 2, 3, 4) or len(raw) != frames * channels * width:
                    raise unsupported()
        except (wave.Error, EOFError) as exc:
            raise unsupported() from exc
        if width == 1:
            pcm = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128
        elif width == 3:
            octets = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
            pcm = ((octets[:, 0] | octets[:, 1] << 8 | octets[:, 2] << 16) ^ 0x800000) - 0x800000
            pcm = pcm.astype(np.float32) / 8388608
        else:
            pcm = np.frombuffer(raw, dtype=f"<i{width}").astype(np.float32) / (2 ** (8 * width - 1))
    elif header.startswith(b"ID3") or (len(header) >= 4 and header[0] == 255 and header[1] & 0xe6 == 0xe2):
        kind = "mp3"
        ffmpeg = ffmpeg_path or shutil.which("ffmpeg")
        if not ffmpeg or not Path(ffmpeg).is_absolute():
            raise AudioError(503, "DECODER_UNAVAILABLE", "MP3 解码器未配置")
        ffprobe = str(Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix))
        source_args = ["-protocol_whitelist", "file", "-f", "mp3"]
        probe = tool_output([ffprobe, "-v", "error", *source_args, "-select_streams", "a:0",
                             "-show_entries", "stream=codec_name,sample_rate,channels", "-of", "json", str(path)])
        try:
            info = json.loads(probe)["streams"][0]
            if info["codec_name"] != "mp3":
                raise unsupported()
            rate, channels = int(info["sample_rate"]), int(info["channels"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise unsupported() from exc
        validate_dimensions(rate, channels, 1, max_seconds)
        # 解到限制以上少量样本以判定是否超限，不能把截断片段当作有效音频。
        raw = tool_output([ffmpeg, "-v", "error", "-nostdin", "-xerror", "-threads", "1", "-filter_threads", "1",
                           "-err_detect", "explode", *source_args, "-i", str(path),
                           "-map", "0:a:0", "-map_metadata", "-1", "-vn", "-sn", "-dn",
                           "-t", str(max_seconds + 0.1), "-ac", str(channels), "-ar", str(rate),
                           "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"])
        if len(raw) % (4 * channels):
            raise unsupported()
        frames = len(raw) // (4 * channels)
        validate_dimensions(rate, channels, frames, max_seconds)
        pcm = np.frombuffer(raw, dtype="<f4").copy()
    else:
        raise unsupported()

    if not np.isfinite(pcm).all():
        raise unsupported()
    return pcm.reshape(-1, channels), {
        "format": kind, "sample_rate": rate, "channels": channels, "num_samples": frames,
        "duration_seconds": frames / rate, "size_bytes": path.stat().st_size,
    }


def resample(signal, source_rate: int, target_rate: int):
    import torch
    import torch.nn.functional as F

    if source_rate == target_rate:
        return signal
    # 有限窗 sinc 抗混叠，重用有理比的相位；分批计算以限制临时张量大小。
    divisor = math.gcd(source_rate, target_rate)
    source, target = source_rate // divisor, target_rate // divisor
    count = (signal.numel() * target + source - 1) // source
    cutoff = 0.94 * min(1.0, target / source)
    radius = math.ceil(12 / cutoff)
    taps = torch.arange(-radius, radius + 1)
    offsets = taps[None, :] - torch.arange(target)[:, None] / target
    window = (0.5 + 0.5 * torch.cos(torch.pi * offsets / radius)) * (offsets.abs() <= radius)
    weights = cutoff * torch.sinc(cutoff * offsets) * window
    weights /= weights.sum(dim=1, keepdim=True)
    padded = F.pad(signal, (radius, radius))
    output = torch.empty(count)
    for start in range(0, count, 16384):
        indices = torch.arange(start, min(count, start + 16384)) * source
        columns = indices.div(target, rounding_mode="floor")[:, None] + radius + taps
        output[start:start + len(indices)] = (padded[columns] * weights[indices % target]).sum(1)
    return output


def positions(length: int, limit: int):
    import torch

    return torch.arange(length) if length <= limit else torch.linspace(0, length - 1, limit).round().long()


def spectrum_view(power, step: float, hop: float, unit: str, max_rows: int) -> dict:
    import torch

    rows = positions(power.shape[0], max_rows)
    columns = positions(power.shape[1], 256)
    # 每张图以自身峰值为 0 dB；静音全为下限。
    ref = max(float(power.max()), EPSILON)
    matrix = power[rows[:, None], columns]
    db = (10 * torch.log10((matrix / ref).clamp_min(EPSILON))).clamp_min(DB_FLOOR)
    return {"shape": list(db.shape), "x_seconds": (columns * hop).tolist(),
            "y": (rows * step).tolist(), "y_unit": unit, "values": db.numpy().round(3).tolist(),
            "unit": "dB", "reference_power": ref, "floor_db": DB_FLOOR}


def analyze(pcm, info: dict, params: Params) -> tuple[dict, dict]:
    import torch

    rate = params.target_sample_rate
    signal = resample(torch.from_numpy(pcm).mean(dim=1), info["sample_rate"], rate)
    if not torch.isfinite(signal).all():
        raise unsupported()
    power = torch.stft(signal, params.n_fft, hop_length=params.hop_length, win_length=params.win_length,
                       window=torch.hann_window(params.win_length), center=True, pad_mode="constant",
                       return_complex=True, onesided=True).abs().square()
    step = rate / params.n_fft
    hop = params.hop_length / rate
    # HTK 频率标度，等 Mel 距离的三角滤波器，不做面积归一化。
    edges = 700 * (10 ** (torch.linspace(0, math.log10(1 + rate / 1400), params.n_mels + 2)) - 1)
    frequencies = torch.arange(power.shape[0]) * step
    rising = (frequencies - edges[:-2, None]) / (edges[1:-1, None] - edges[:-2, None])
    falling = (edges[2:, None] - frequencies) / (edges[2:, None] - edges[1:-1, None])
    mel = torch.minimum(rising, falling).clamp_min(0) @ power
    if not torch.isfinite(power).all() or not torch.isfinite(mel).all():
        raise unsupported()
    rms = float(signal.square().mean().sqrt())
    peak = float(signal.abs().max())
    # 频率统计避开两侧零填充帧，保留短文件可用的全部帧。
    margin = math.ceil(params.n_fft / 2 / params.hop_length)
    stable = power[:, margin:-margin] if power.shape[1] > 2 * margin else power
    dominant = int(stable.mean(1).argmax()) * step if peak else None
    block = math.ceil(signal.numel() / 1000)
    body = signal[:signal.numel() // block * block].reshape(-1, block)
    lows, highs = body.amin(1).tolist(), body.amax(1).tolist()
    if signal.numel() % block:
        tail = signal[body.numel():]
        lows.append(float(tail.min()))
        highs.append(float(tail.max()))
    wave = {"shape": [2, len(lows)], "unit": "normalized PCM",
            "x_seconds": [i * block / rate for i in range(len(lows))], "min": lows, "max": highs}
    stft = spectrum_view(power, step, hop, "Hz", 192)
    mel_view = spectrum_view(mel, 1, hop, "Mel bin", 128)
    result = {
        "original_info": info, "params": params.model_dump(), "algorithm_version": ALGORITHM,
        "preprocess": {"actual_sample_rate": rate, "mono": True, "num_samples": signal.numel()},
        "waveform": {"shape": [1, signal.numel()]},
        "stft": {"shape": [1, *power.shape], "frequency_bins": power.shape[0], "time_frames": power.shape[1],
                 "frequency_step_hz": step, "hop_seconds": hop, "power_scale": "|STFT|²",
                 "db_config": {"reference_power": stft["reference_power"], "floor_db": DB_FLOOR, "epsilon": EPSILON}},
        "mel": {"shape": [1, *mel.shape], "mel_scale": "htk", "norm": None, "f_min": 0, "f_max": rate / 2,
                "db_config": {"reference_power": mel_view["reference_power"], "floor_db": DB_FLOOR, "epsilon": EPSILON}},
        "statistics": {"rms": rms, "peak_amplitude": peak, "peak_frequency_hz": dominant},
    }
    return result, {"wave": wave, "stft": stft, "mel": mel_view}

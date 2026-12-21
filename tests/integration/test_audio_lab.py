"""真实 HTTP/MySQL/CPU worker 测试，音频为运行时原创合成。"""
import hashlib
import io
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4
import wave

import httpx
import numpy as np
import pytest

BASE = os.environ.get("AUDIOMIND_AUDIO_TEST_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not BASE, reason="未配置真实 Audio Lab 测试 URL")]


def tone(seconds=1, rate=16000):
    data = io.BytesIO()
    samples = np.round(16000 * np.sin(np.arange(rate * seconds) * 2 * np.pi * 440 / rate))
    with wave.open(data, "wb") as audio:
        audio.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        audio.writeframes(samples.astype("<i2").tobytes())
    return data.getvalue()


def body(reply, code):
    assert reply.status_code == code, (reply.status_code, reply.text[:200])
    return reply.json()["data"]


def account(client, name):
    username = f"p07_{name}_{uuid4().hex[:10]}"
    password = f"Test-only-{uuid4()}"
    user = body(client.post("/auth/register", json={
        "username": username, "email": f"{username}@example.test", "password": password,
    }), 201)
    access = body(client.post("/auth/login", json={"identifier": username, "password": password}), 200)
    return user["id"], {"Authorization": f"Bearer {access['access_token']}"}


def await_analysis(client, headers, key):
    for _ in range(80):
        analysis = body(client.get(f"/audio/analysis/{key}", headers=headers), 200)
        if analysis["status"] in ("success", "failed"):
            assert analysis["status"] == "success", analysis.get("error_code")
            return analysis
        time.sleep(.25)
    pytest.fail("worker 未在 20 秒内完成分析")


def test_audio_lab_real_http_mysql_worker(tmp_path):
    ffmpeg = os.environ["AUDIO_FFMPEG_PATH"]
    root = Path(os.environ["PRIVATE_AUDIO_ROOT"])
    path = tmp_path / "original.wav"
    data = tone()
    path.write_bytes(data)
    mp3_path = tmp_path / "original.mp3"
    subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-c:a", "libmp3lame", str(mp3_path)], check=True)
    mp3 = mp3_path.read_bytes()
    print(f"WAV SHA256 {hashlib.sha256(data).hexdigest()} / MP3 SHA256 {hashlib.sha256(mp3).hexdigest()}")

    with httpx.Client(base_url=BASE, timeout=25, trust_env=False) as client:
        assert body(client.get("/health/live"), 200)["liveness"] == "alive"
        owner, headers = account(client, "a")
        _, other = account(client, "b")
        assert client.get("/audio/files").status_code == 401
        assert client.post("/audio/upload", files={"file": ("tone.wav", data)}).status_code == 401
        rejected = client.post("/audio/upload", headers=headers, files={"file": ("bad.wav", b"MZ invalid")})
        assert rejected.status_code == 415
        assert rejected.json()["error"]["code"] == "UNSUPPORTED_MEDIA"
        too_long = client.post("/audio/upload", headers=headers, files={"file": ("long.wav", tone(61, 8000))})
        assert too_long.status_code == 422
        assert too_long.json()["error"]["code"] == "AUDIO_TOO_LONG"
        chunk = b"x" * 65536
        boundary = "audio-limit-test"
        def oversized():
            yield (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"large.wav\"\r\n\r\n").encode()
            for _ in range(481):
                yield chunk
            yield f"\r\n--{boundary}--\r\n".encode()
        large = client.post("/audio/upload", headers={**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"},
                            content=oversized())
        assert large.status_code == 413
        assert not list((root / owner).iterdir())
        assert not body(client.get("/audio/files", headers=other), 200)["items"]

        wav_file = body(client.post("/audio/upload", headers=headers, files={"file": ("..\\..\\original.wav", data)}), 201)
        assert wav_file["original_name"] == "original.wav"
        wav_id = wav_file["audio_id"]
        mp3_file = body(client.post("/audio/upload", headers=headers, files={"file": ("original.mp3", mp3)}), 201)
        mp3_id = mp3_file["audio_id"]
        assert mp3_file["metadata"]["format"] == "mp3" and mp3_file["metadata"]["duration_seconds"] == pytest.approx(1, abs=.08)
        assert {f["audio_id"] for f in body(client.get("/audio/files", headers=headers), 200)["items"]} == {wav_id, mp3_id}
        playback = f"/audio/files/{wav_id}/content"
        r = client.get(playback, headers={**headers, "Range": "bytes=0-11"})
        assert r.status_code == 206 and r.content == data[:12] and "no-store" in r.headers["cache-control"]
        assert client.get(playback, headers=other).status_code == 404
        assert client.delete(f"/audio/files/{wav_id}", headers=other).status_code == 404

        request = {"audio_id": wav_id, "request_id": str(uuid4())}
        assert client.post("/audio/analyze", headers=other, json=request).status_code == 404
        assert client.post("/audio/analyze", headers=headers, json={
            **request, "params": {"n_fft": 512, "win_length": 128, "hop_length": 512},
        }).status_code == 422
        queued = body(client.post("/audio/analyze", headers=headers, json=request), 202)
        analysis_id = queued["analysis_id"]
        job_id = queued["job_id"]
        assert body(client.post("/audio/analyze", headers=headers, json=request), 202)["analysis_id"] == analysis_id
        assert client.post("/audio/analyze", headers=headers, json={**request, "audio_id": mp3_id}).status_code == 409
        assert client.get(f"/jobs/{job_id}", headers=other).status_code == 404
        assert client.get(f"/audio/analysis/{analysis_id}", headers=other).status_code == 404

        result = await_analysis(client, headers, analysis_id)
        assert result["stft"]["shape"] == [1, 513, 63]
        assert result["statistics"]["peak_frequency_hz"] == pytest.approx(440, abs=15.625)
        assert body(client.get(f"/jobs/{job_id}", headers=headers), 200)["result_ref"] == analysis_id
        for kind in ("wave", "stft", "mel"):
            endpoint = f"/audio/analysis/{analysis_id}/artifacts/{kind}"
            display = body(client.get(endpoint, headers=headers), 200)
            assert display["shape"] == result["artifacts"][kind]["shape"]
            assert client.get(endpoint, headers=other).status_code == 404
        assert client.post("/sessions", headers=other, json={"analysis_id": analysis_id}).status_code == 404
        associated = body(client.post("/sessions", headers=headers, json={"analysis_id": analysis_id}), 201)
        sid = associated["session_id"]
        question = {"session_id": sid, "request_id": str(uuid4()), "question": "主峰有多少 Hz？"}
        assert client.post("/chat", headers=headers, json={**question, "analysis_id": str(uuid4())}).status_code == 409
        assert client.post("/chat", headers=other, json=question).status_code == 404
        rest = body(client.post("/chat", headers=headers, json=question), 200)
        assert rest["answer_type"] == "audio_analysis" and rest["analysis_id"] == analysis_id and "437.50 Hz" in rest["answer"]
        assert rest["citations"] == []
        retry = body(client.post("/chat", headers=headers, json=question), 200)
        assert retry["message_id"] == rest["message_id"]
        sse = client.post("/chat/stream", headers=headers, json={**question, "request_id": str(uuid4()), "question": "Mel 有多少滤波器？"})
        assert sse.status_code == 200
        assert [line for line in sse.text.splitlines() if line.startswith("event:")] == [
            "event: start", "event: status", "event: delta", "event: citations", "event: done",
        ]
        assert "64 个 HTK" in sse.text and analysis_id in sse.text
        assert len(body(client.get(f"/sessions/{sid}/messages", headers=headers), 200)["items"]) == 4

        again = body(client.post("/audio/analyze", headers=headers, json={**request, "request_id": str(uuid4())}), 202)
        assert again["analysis_id"] != analysis_id
        await_analysis(client, headers, again["analysis_id"])
        mp3_run = body(client.post("/audio/analyze", headers=headers,
                                  json={"audio_id": mp3_id, "request_id": str(uuid4())}), 202)
        mp3_result = await_analysis(client, headers, mp3_run["analysis_id"])
        assert mp3_result["statistics"]["peak_frequency_hz"] == pytest.approx(440, abs=15.625)
        print("WAV STFT", result["stft"]["shape"], "Mel", result["mel"]["shape"],
              "peak", result["statistics"]["peak_frequency_hz"],
              "/ MP3 STFT", mp3_result["stft"]["shape"], "peak", mp3_result["statistics"]["peak_frequency_hz"])

        assert client.delete(f"/audio/analysis/{analysis_id}", headers=headers).status_code == 202
        assert client.get(f"/audio/analysis/{analysis_id}/artifacts/wave", headers=headers).status_code == 404
        assert client.post("/chat", headers=headers, json={**question, "request_id": str(uuid4())}).status_code == 404
        assert client.get(playback, headers=headers).status_code == 200
        for key in (wav_id, mp3_id):
            assert client.delete(f"/audio/files/{key}", headers=headers).status_code == 202
            assert client.get(f"/audio/files/{key}/content", headers=headers).status_code == 404
        assert client.get(f"/audio/analysis/{again['analysis_id']}", headers=headers).status_code == 404
        assert body(client.get("/sessions", headers=headers), 200)["items"][0]["analysis_state"] == "unavailable"
        for _ in range(30):
            if not list((root / owner).iterdir()):
                break
            time.sleep(.25)
        assert not list((root / owner).iterdir())
        assert client.delete(f"/sessions/{sid}", headers=headers).status_code == 204


def test_licensed_piano_recording():
    source = os.environ.get("AUDIOMIND_AUDIO_LICENSED_WAV")
    if not source:
        pytest.skip("未配置经许可的本地钢琴录音")
    path = Path(source)
    print(f"CC0 piano / SHA256 {hashlib.sha256(path.read_bytes()).hexdigest()}")
    with httpx.Client(base_url=BASE, timeout=25, trust_env=False) as client:
        _, headers = account(client, "cc0")
        with path.open("rb") as handle:
            file = body(client.post("/audio/upload", headers=headers, files={"file": (path.name, handle)}), 201)
        key = file["audio_id"]
        try:
            assert file["metadata"]["format"] == "wav"
            assert .15 < file["metadata"]["duration_seconds"] <= 60
            queued = body(client.post("/audio/analyze", headers=headers,
                                      json={"audio_id": key, "request_id": str(uuid4())}), 202)
            peak = await_analysis(client, headers, queued["analysis_id"])
            stats = peak["statistics"]
            assert stats["rms"] > .001 and stats["peak_frequency_hz"] is not None
            for kind in ("wave", "stft", "mel"):
                endpoint = peak["artifacts"][kind]["authorized_endpoint"]
                assert endpoint == f"/api/v1/audio/analysis/{queued['analysis_id']}/artifacts/{kind}"
                chart = body(client.get(httpx.URL(BASE).copy_with(path=endpoint), headers=headers), 200)
                assert chart["shape"] == peak["artifacts"][kind]["shape"]
            print("CC0 piano", file["metadata"], "STFT", peak["stft"]["shape"],
                  "Mel", peak["mel"]["shape"], "RMS", stats["rms"], "peak Hz", stats["peak_frequency_hz"])
        finally:
            assert client.delete(f"/audio/files/{key}", headers=headers).status_code == 202

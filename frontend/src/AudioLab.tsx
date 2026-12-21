import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import { authorized, errorText, json, post } from './api';
import type { Artifact, Kind } from './AudioChart';

const AudioChart = lazy(() => import('./AudioChart'));
const labels = { wave: 'Waveform', stft: 'STFT', mel: 'Mel Spectrogram' };
const statuses = { queued: '排队中', running: '计算中', success: '已完成', failed: '分析失败' };
type Metadata = { format: string; sample_rate: number; channels: number; duration_seconds: number; size_bytes: number };
type AudioFile = { audio_id: string; original_name: string; metadata: Metadata };
type Analysis = {
  analysis_id: string; audio_id: string; status: keyof typeof statuses; error_code?: string;
  waveform?: { shape: number[] };
  stft?: { shape: number[]; frequency_step_hz: number; hop_seconds: number };
  mel?: { shape: number[]; mel_scale: string };
  params?: { target_sample_rate: number; hop_length: number; win_length: number; n_fft: number; n_mels: number };
  statistics?: { rms: number; peak_amplitude: number; peak_frequency_hz: number | null };
};
type List<T> = { items: T[] };
const defaults = { target_sample_rate: 16000, n_fft: 1024, win_length: 1024, hop_length: 256, n_mels: 64 };

export default function AudioLab({ token, onDiscuss, initialAnalysis }: {
  token: string; onDiscuss: (id: string) => Promise<void>; initialAnalysis: string;
}) {
  const [files, setFiles] = useState<AudioFile[]>([]);
  const [history, setHistory] = useState<Analysis[]>([]);
  const [fileID, setFileID] = useState('');
  const [analysisID, setAnalysisID] = useState(initialAnalysis);
  const [detail, setDetail] = useState<Analysis | null>(null);
  const [params, setParams] = useState(defaults);
  const [kind, setKind] = useState<Kind>('wave');
  const [artifact, setArtifact] = useState<Artifact | null>(null);
  const [audioURL, setAudioURL] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(Boolean(token));
  const selected = files.find(file => file.audio_id === fileID);
  const valid = params.hop_length <= params.win_length && params.win_length <= params.n_fft;

  const refresh = useCallback(async (signal?: AbortSignal) => {
    if (!token) return;
    const [uploaded, results] = await Promise.all([
      json<List<AudioFile>>(token, '/audio/files?page_size=100', { signal }),
      json<List<Analysis>>(token, '/audio/analyses?page_size=100', { signal }),
    ]);
    if (signal?.aborted) return;
    setFiles(uploaded.items);
    setFileID(current => uploaded.items.some(file => file.audio_id === current) ? current : uploaded.items[0]?.audio_id ?? '');
    setHistory(results.items);
  }, [token]);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal).catch(e => {
      if (!controller.signal.aborted) setError(errorText(e));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [refresh]);

  useEffect(() => {
    setDetail(null);
    if (!token || !analysisID) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function poll() {
      try {
        const result = await json<Analysis>(token, `/audio/analysis/${analysisID}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setDetail(result);
        setHistory(current => current.map(item => item.analysis_id === result.analysis_id ? result : item));
        if (result.status === 'queued' || result.status === 'running') timer = window.setTimeout(poll, 850);
        else setFileID(result.audio_id);
      } catch (e) {
        if (!controller.signal.aborted) setError(errorText(e));
      }
    }
    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [token, analysisID]);

  const ready = analysisID === detail?.analysis_id && detail.status === 'success';
  useEffect(() => {
    setArtifact(null);
    if (!ready) return;
    const controller = new AbortController();
    void json<Artifact>(token, `/audio/analysis/${analysisID}/artifacts/${kind}`, { signal: controller.signal })
      .then(value => { if (!controller.signal.aborted) setArtifact(value); })
      .catch(e => { if (!controller.signal.aborted) setError(errorText(e)); });
    return () => controller.abort();
  }, [analysisID, kind, ready, token]);

  useEffect(() => {
    setAudioURL('');
    if (!token || !fileID) return;
    const controller = new AbortController();
    let url = '';
    void authorized(token, `/audio/files/${fileID}/content`, { signal: controller.signal })
      .then(reply => reply.blob()).then(blob => {
        if (controller.signal.aborted) return;
        url = URL.createObjectURL(blob);
        setAudioURL(url);
      }).catch(e => { if (!controller.signal.aborted) setError(errorText(e)); });
    return () => { controller.abort(); if (url) URL.revokeObjectURL(url); };
  }, [fileID, token]);

  const act = async (action: () => Promise<void>) => {
    setError('');
    setBusy(true);
    try { await action(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const upload = (file: File | undefined) => {
    if (!file || !token || busy) return;
    if (file.size > 30 * 1024 ** 2) { setError('音频文件不能超过 30 MiB。'); return; }
    void act(async () => {
      const body = new FormData();
      body.set('file', file);
      const created = await json<AudioFile>(token, '/audio/upload', { method: 'POST', body });
      await refresh();
      setFileID(created.audio_id);
    });
  };

  function queue() {
    if (!selected || !valid) return;
    void act(async () => {
      const job = await json<Analysis>(token, '/audio/analyze', post({
        request_id: crypto.randomUUID(), audio_id: selected.audio_id, params,
      }));
      setAnalysisID(job.analysis_id);
      await refresh();
    });
  }

  function remove(isFile: boolean) {
    const id = isFile ? fileID : analysisID;
    if (!id || !window.confirm(isFile ? '删除音频及其全部分析？旧会话文字仍可在问答中查看。' : '删除这条分析？原音频仍可重新分析。')) return;
    void act(async () => {
      await authorized(token, `/audio/${isFile ? 'files' : 'analysis'}/${id}`, { method: 'DELETE' });
      if (!isFile || detail?.audio_id === id ||
        history.some(item => item.analysis_id === analysisID && item.audio_id === id)) setAnalysisID('');
      await refresh();
    });
  }

  const exportJSON = () => {
    if (!artifact || !detail) return;
    const url = URL.createObjectURL(new Blob([JSON.stringify({ analysis_id: analysisID, params: detail.params, artifact }, null, 2)], {
      type: 'application/json',
    }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `audiomind-${kind}.json`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  return <section className="lab">
    <header className="lab-heading"><h1>音频分析实验室</h1><p>上传音频，查看波形、频谱和本地计算结果。</p></header>
    {!token && <p className="lab-notice">连接账户后可以上传、播放和分析音频。</p>}
    {error && <p role="alert" className="lab-error">{error}</p>}
    {token && <div className="lab-layout">
      <div className="lab-settings">
        <section className="lab-panel">
          <h2>音频文件</h2>
          <label className="upload-zone" onDragOver={event => event.preventDefault()}
            onDrop={event => { event.preventDefault(); if (event.dataTransfer.files.length === 1) upload(event.dataTransfer.files[0]); }}>
            <strong>{busy ? '正在处理…' : '选择音频或拖放到这里'}</strong><span>PCM WAV / MP3 · 30 MiB · 60 秒</span>
            <input type="file" aria-label="上传音频" accept=".wav,.mp3,audio/wav,audio/mpeg" disabled={busy}
              onChange={event => { upload(event.target.files?.[0]); event.target.value = ''; }} />
          </label>
          {loading ? <p role="status">正在读取音频文件…</p> : files.length > 0 ?
            <label className="lab-field">已上传文件<select value={fileID} onChange={e => setFileID(e.target.value)}>
              {files.map(file => <option key={file.audio_id} value={file.audio_id}>{file.original_name}</option>)}
            </select></label> : <p className="muted">这里会显示你上传的文件。</p>}
          {selected && <>
            <p className="lab-file-meta">{selected.metadata.format.toUpperCase()} · {selected.metadata.sample_rate} Hz · {selected.metadata.channels} 声道 · {selected.metadata.duration_seconds.toFixed(2)} 秒</p>
            {audioURL && <audio controls src={audioURL} aria-label="播放原音频" />}
            <button type="button" className="danger" disabled={busy} onClick={() => remove(true)}>删除音频</button>
          </>}
        </section>
        <section className="lab-panel">
          <h2>分析参数</h2>
          <div className="param-grid">
            <label className="lab-field">采样率<select value={params.target_sample_rate} onChange={e => setParams({ ...params, target_sample_rate: +e.target.value })}>
              {[16000, 22050, 44100].map(value => <option key={value} value={value}>{value} Hz</option>)}
            </select></label>
            <label className="lab-field">FFT<select value={params.n_fft} onChange={e => setParams({ ...params, n_fft: +e.target.value, win_length: +e.target.value })}>
              {[512, 1024, 2048].map(value => <option key={value}>{value}</option>)}
            </select></label>
            <label className="lab-field">窗长<input type="number" min="128" max={params.n_fft} value={params.win_length}
              onChange={e => setParams({ ...params, win_length: +e.target.value })} /></label>
            <label className="lab-field">Hop<select value={params.hop_length} onChange={e => setParams({ ...params, hop_length: +e.target.value })}>
              {[128, 256, 512].map(value => <option key={value}>{value}</option>)}
            </select></label>
            <label className="lab-field">Mel bins<select value={params.n_mels} onChange={e => setParams({ ...params, n_mels: +e.target.value })}>
              {[32, 64, 128].map(value => <option key={value}>{value}</option>)}
            </select></label>
          </div>
          {!valid && <p className="lab-error">窗长必须介于 Hop 和 FFT 之间。</p>}
          <button type="button" className="primary" disabled={!selected || busy || !valid} onClick={queue}>开始分析</button>
        </section>
        <section className="lab-panel">
          <h2>分析记录</h2>
          {history.length === 0 ? <p className="muted">暂无分析记录。</p> : <ul className="analysis-list">
            {history.map(item => <li key={item.analysis_id}>
              <button type="button" aria-pressed={analysisID === item.analysis_id} onClick={() => setAnalysisID(item.analysis_id)}>
                <span>{files.find(file => file.audio_id === item.audio_id)?.original_name ?? '音频分析'}</span>
                <small>{statuses[item.status]} · {item.analysis_id.slice(0, 8)}</small>
              </button>
            </li>)}
          </ul>}
        </section>
      </div>
      <section className="lab-panel lab-result">
        <div className="lab-result-title"><h2>分析结果</h2>{detail && <span className="analysis-status" role="status">{statuses[detail.status]}</span>}</div>
        {!detail && <p className="lab-notice">{analysisID ? '正在读取分析记录…' : '选择文件开始分析，或打开已有记录。'}</p>}
        {detail?.status === 'failed' && <p className="lab-error" role="alert">分析未完成（{detail.error_code ?? 'UNKNOWN'}）。可以重新发起分析。</p>}
        {detail && (detail.status === 'queued' || detail.status === 'running') && <progress aria-label="分析正在执行" />}
        {ready && detail.statistics && <>
          <dl className="audio-stats">
            <div><dt>RMS</dt><dd>{detail.statistics.rms.toFixed(5)}</dd></div>
            <div><dt>峰值振幅</dt><dd>{detail.statistics.peak_amplitude.toFixed(5)}</dd></div>
            <div><dt>主峰频率</dt><dd>{detail.statistics.peak_frequency_hz === null ? '不适用' : `${detail.statistics.peak_frequency_hz.toFixed(2)} Hz`}</dd></div>
            <div><dt>频率栅格</dt><dd>{detail.stft?.frequency_step_hz.toFixed(3)} Hz</dd></div>
          </dl>
          <div className="lab-chart-tools">
            <div className="lab-tabs" aria-label="分析图表">
              {(Object.keys(labels) as Kind[]).map(tab => <button type="button" key={tab} aria-pressed={kind === tab}
                onClick={() => setKind(tab)}>{labels[tab]}</button>)}
            </div>
            <button type="button" disabled={!artifact} onClick={exportJSON}>导出 JSON</button>
          </div>
          <div className="lab-chart-frame">
            {artifact ? <Suspense fallback={<p role="status">正在加载图表…</p>}>
              <AudioChart artifact={artifact} title={labels[kind]} />
            </Suspense> : <p role="status">正在读取图表数据…</p>}
          </div>
          <p className="lab-file-meta">计算维度 {(kind === 'wave' ? detail.waveform : detail[kind])?.shape.join(' × ')}
            {artifact && <> · 绘图维度 {artifact.shape.join(' × ')} · {artifact.unit}
              {'reference_power' in artifact && <>（参考功率 {artifact.reference_power.toPrecision(4)}，下限 {artifact.floor_db} dB）</>}</>}
          </p>
          <p className="lab-file-meta">{detail.params?.target_sample_rate} Hz · Hann 窗 {detail.params?.win_length} ·
            FFT {detail.params?.n_fft} · Hop {detail.params?.hop_length}（{((detail.stft?.hop_seconds ?? 0) * 1000).toFixed(2)} ms）· Mel {detail.params?.n_mels}</p>
          <div className="lab-actions">
            <button type="button" className="primary" disabled={busy} onClick={() => void act(() => onDiscuss(analysisID))}>针对该音频继续提问</button>
            <button type="button" className="danger" disabled={busy} onClick={() => remove(false)}>删除分析</button>
          </div>
        </>}
      </section>
    </div>}
  </section>;
}

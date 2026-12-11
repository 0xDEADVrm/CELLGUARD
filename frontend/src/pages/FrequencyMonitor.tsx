import { useEffect, useState, type FormEvent } from "react";
import { Card, DataStatus, ErrorBox, Field, KV, Loading, Note, Page, Pill, Plot } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface Cap { id: number; label: string; sha256: string; sample_rate_hz: number; center_frequency_hz: number; num_samples: number; duration_s: number; receiver: string; data_status: string; acquired_at: string; has_ground_truth: boolean; sample_format: string; calibration_date: string | null }
interface Peak { offset_hz: number; frequency_hz: number; power_dbfs: number; snr_db: number; width_3db_hz: number; kind: string; freq_uncertainty_hz: number }
interface Analysis {
  capture: Cap; analysis_run_id: number; parameters: Record<string, string | number>;
  psd: { freqs_hz: number[]; psd_dbfs_per_hz: number[] }; noise_floor: { density_dbfs_per_hz: number; total_dbfs: number; uncertainty_db: number; method: string; assumption: string };
  total_power_dbfs: number; peaks: Peak[];
  spectrogram: { freqs_hz: number[]; times_s: number[]; psd_db: number[][]; frame_duration_s: number; df_hz: number };
  occupancy: { center_offset_hz: number; bandwidth_hz: number; occupancy: number; frames: number; busy_timeline: number[] }[];
  baseline_deviation: { f_lo_hz: number; f_hi_hz: number; max_delta_db: number; max_z: number; kind: string }[];
  ground_truth_comparison: { noise_density_error_db: number; tones: { true_offset_hz: number; est_offset_hz: number; freq_error_hz: number; power_error_db: number; within_bin_tolerance: boolean }[]; occupancy: { true_duty: number; center: number }[] } | null;
  alerts_created: number[]; notes: string[];
}

export default function FrequencyMonitor() {
  const { can } = useAuth();
  const { data: caps, reload } = useApi<Cap[]>("/api/spectrum/captures");
  const { data: presets } = useApi<string[]>("/api/spectrum/presets");
  const [sel, setSel] = useState<number | null>(null);
  const [params, setParams] = useState({ nperseg: 4096, window: "hann", threshold_db: 10, stft_nperseg: 256 });
  useEffect(() => { if (caps?.length && sel === null) setSel(caps.find((c) => c.label.includes("narrowband_spur"))?.id ?? caps[0].id); }, [caps, sel]);
  const an = useAction((id: number, persist: boolean) => api.get<Analysis>(`/api/spectrum/captures/${id}/analyze?${new URLSearchParams({ ...Object.fromEntries(Object.entries(params).map(([k, v]) => [k, String(v)])), persist_alerts: String(persist) })}`));
  useEffect(() => { if (sel) an.run(sel, false); }, [sel]); // eslint-disable-line react-hooks/exhaustive-deps
  const [preset, setPreset] = useState("narrowband_spur");
  const [seed, setSeed] = useState(7);
  const gen = useAction(async () => { const c = await api.post<Cap>("/api/spectrum/captures/synthetic", { preset, seed }); reload(); setSel(c.id); });
  const up = useAction(async (f: FormData) => { const c = await api.upload<Cap>("/api/spectrum/captures/upload", f); reload(); setSel(c.id); });
  const a = an.result;

  return (
    <Page title="Frequency Monitor" subtitle="FFT/Welch PSD, STFT spectrogram, noise-floor estimation, emission detection, channel occupancy and baseline anomaly detection on recorded or synthetic IQ (receive-only)."
      actions={<select className="input w-96" value={sel ?? ""} onChange={(e) => setSel(Number(e.target.value))}>{caps?.map((c) => <option key={c.id} value={c.id}>#{c.id} {c.label}</option>)}</select>}>
      <div className="grid gap-4 xl:grid-cols-3">
        <Card title="Analysis parameters">
          <div className="grid grid-cols-2 gap-2">
            <Field label="FFT segment N"><select className="input" value={params.nperseg} onChange={(e) => setParams({ ...params, nperseg: +e.target.value })}>{[1024, 2048, 4096, 8192, 16384].map((n) => <option key={n}>{n}</option>)}</select></Field>
            <Field label="Window"><select className="input" value={params.window} onChange={(e) => setParams({ ...params, window: e.target.value })}>{["hann", "hamming", "blackmanharris", "flattop", "boxcar"].map((n) => <option key={n}>{n}</option>)}</select></Field>
            <Field label="Detection threshold (dB over noise)"><input className="input" type="number" value={params.threshold_db} onChange={(e) => setParams({ ...params, threshold_db: +e.target.value })} /></Field>
            <Field label="STFT segment"><select className="input" value={params.stft_nperseg} onChange={(e) => setParams({ ...params, stft_nperseg: +e.target.value })}>{[128, 256, 512, 1024].map((n) => <option key={n}>{n}</option>)}</select></Field>
          </div>
          <div className="mt-3 flex gap-2"><button className="btn" disabled={!sel || an.busy} onClick={() => sel && an.run(sel, false)}>{an.busy ? "Analyzing…" : "Analyze"}</button>
            {can("viewer") && <button className="btn-ghost" disabled={!sel || an.busy} onClick={() => sel && an.run(sel, true)}>Analyze + raise alerts</button>}</div>
        </Card>
        <Card title="New synthetic capture">
          <Field label="Preset"><select className="input" value={preset} onChange={(e) => setPreset(e.target.value)}>{presets?.map((p) => <option key={p}>{p}</option>)}</select></Field>
          <div className="mt-2"><Field label="Seed"><input className="input" type="number" value={seed} onChange={(e) => setSeed(+e.target.value)} /></Field></div>
          <button className="btn mt-3" disabled={!can("analyst") || gen.busy} onClick={() => gen.run()}>Generate</button>
          <ErrorBox error={gen.error} />
          <p className="mt-2 text-xs text-slate-500">Generated mathematically; nothing is transmitted. Ground truth is stored for validation.</p>
        </Card>
        <Card title="Upload authorized recording (cf32)">
          <form className="space-y-2" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); up.run(new FormData(e.currentTarget)); }}>
            <input className="input" type="file" name="file" required />
            <div className="grid grid-cols-2 gap-2">
              <input className="input" name="sample_rate_hz" placeholder="Sample rate Hz" required />
              <input className="input" name="center_frequency_hz" placeholder="Centre freq Hz" required />
              <input className="input" name="receiver" placeholder="Receiver / antenna" required />
              <input className="input" name="authorization_ref" placeholder="Authorization ref" required />
              <input className="input" name="calibration_date" placeholder="Calibration date (opt.)" />
              <input className="input" name="gain_db" placeholder="Gain dB (opt.)" />
            </div>
            <button className="btn" disabled={!can("analyst") || up.busy}>Upload</button>
            <ErrorBox error={up.error} />
          </form>
        </Card>
      </div>
      <ErrorBox error={an.error} />
      {!a ? (an.busy ? <Loading what="Computing spectrum" /> : null) : (
        <>
          <div className="grid gap-4 xl:grid-cols-[1fr_380px]">
            <Card title="Power spectral density" right={<DataStatus s={a.capture.data_status} />}>
              <Plot height={340} data={[
                { x: a.psd.freqs_hz.map((f) => f / 1e3), y: a.psd.psd_dbfs_per_hz, mode: "lines", line: { color: "#38bdf8", width: 1 }, name: "PSD" },
                { x: [a.psd.freqs_hz[0] / 1e3, a.psd.freqs_hz[a.psd.freqs_hz.length - 1] / 1e3], y: [a.noise_floor.density_dbfs_per_hz, a.noise_floor.density_dbfs_per_hz], mode: "lines", line: { color: "#f59e0b", dash: "dash" }, name: "noise floor" },
                { x: a.peaks.map((p) => p.offset_hz / 1e3), y: a.peaks.map((p) => a.noise_floor.density_dbfs_per_hz + p.snr_db), mode: "markers", marker: { color: "#f43f5e", size: 9, symbol: "triangle-down" }, name: "detections" },
                ...a.baseline_deviation.map((d, i) => ({ x: [d.f_lo_hz / 1e3, d.f_hi_hz / 1e3], y: [a.noise_floor.density_dbfs_per_hz - 3, a.noise_floor.density_dbfs_per_hz - 3], mode: "lines", line: { color: "#e879f9", width: 6 }, name: i === 0 ? "baseline deviation" : undefined, showlegend: i === 0 })),
              ]} layout={{ xaxis: { title: { text: `offset from ${fmt.hz(a.capture.center_frequency_hz)} [kHz]` } }, yaxis: { title: { text: "dBFS/Hz" } } }} />
            </Card>
            <Card title="Capture & method">
              <KV rows={[["Capture", `#${a.capture.id} ${a.capture.label}`], ["SHA-256", <span key="h" className="mono">{a.capture.sha256.slice(0, 32)}…</span>],
                ["Fs / Fc", `${fmt.hz(a.capture.sample_rate_hz)} / ${fmt.hz(a.capture.center_frequency_hz)}`], ["Samples", `${a.capture.num_samples.toLocaleString()} (${(a.capture.duration_s * 1e3).toFixed(1)} ms)`],
                ["Receiver", a.capture.receiver], ["Bin spacing Δf", `${fmt.num(Number(a.parameters.bin_spacing_hz), 2)} Hz`], ["Segments (eff.)", `${a.parameters.segments} (${a.parameters.effective_segments})`],
                ["Noise floor", `${fmt.num(a.noise_floor.density_dbfs_per_hz)} ± ${fmt.num(a.noise_floor.uncertainty_db, 3)} dBFS/Hz`], ["Total power", `${fmt.num(a.total_power_dbfs)} dBFS`], ["Analysis run", `#${a.analysis_run_id} (v${a.parameters.algo_version})`]]} />
              <p className="mt-2 text-[11px] text-slate-500">{a.noise_floor.method}. Assumption: {a.noise_floor.assumption}.</p>
            </Card>
          </div>
          <Card title="Spectrogram (STFT)">
            <Plot height={340} data={[{ type: "heatmap", x: a.spectrogram.freqs_hz.map((f) => f / 1e3), y: a.spectrogram.times_s.map((t) => t * 1e3), z: a.spectrogram.psd_db, colorscale: "Viridis", colorbar: { title: { text: "dBFS/Hz" } } }]}
              layout={{ xaxis: { title: { text: "offset [kHz]" } }, yaxis: { title: { text: "time [ms]" } } }} />
            <p className="text-xs text-slate-500">Frame {fmt.num(a.spectrogram.frame_duration_s * 1e6, 1)} µs, Δf {fmt.num(a.spectrogram.df_hz, 1)} Hz (time–frequency resolution trade-off). Display decimated by power averaging.</p>
          </Card>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title={`Detected emissions (${a.peaks.length})`}>
              <table className="tbl"><thead><tr><th>Kind</th><th>Frequency</th><th>Offset</th><th>Power</th><th>SNR</th><th>Width</th></tr></thead>
                <tbody>{a.peaks.map((p, i) => <tr key={i}><td><Pill tone={p.kind === "wideband" ? "sky" : "amber"}>{p.kind}</Pill></td><td className="mono">{fmt.hz(p.frequency_hz)}</td><td className="mono">{fmt.num(p.offset_hz, 2)} Hz ±{fmt.num(p.freq_uncertainty_hz, 2)}</td><td>{fmt.num(p.power_dbfs)} dBFS</td><td>{fmt.num(p.snr_db, 1)} dB</td><td>{fmt.hz(p.width_3db_hz)}</td></tr>)}</tbody></table>
            </Card>
            <Card title="Channel occupancy (energy detection, 6 dB over noise)">
              {a.occupancy.length === 0 ? <p className="text-sm text-slate-400">No wideband channels detected.</p> : a.occupancy.map((o, i) => (
                <div key={i} className="mb-2">
                  <div className="text-sm">Channel @ {fmt.hz(o.center_offset_hz)} (BW {fmt.hz(o.bandwidth_hz)}): <b>{(o.occupancy * 100).toFixed(1)}%</b> of {o.frames} frames</div>
                  <Plot height={70} data={[{ type: "heatmap", z: [o.busy_timeline], colorscale: [[0, "#0f172a"], [1, "#22c55e"]], showscale: false }]} layout={{ margin: { l: 5, r: 5, t: 5, b: 5 }, xaxis: { visible: false }, yaxis: { visible: false } }} />
                </div>))}
            </Card>
          </div>
          {a.ground_truth_comparison && (
            <Card title="Validation against ground truth (synthetic capture)">
              <KV rows={[["Noise-density error", `${fmt.num(a.ground_truth_comparison.noise_density_error_db, 3)} dB`]]} />
              {a.ground_truth_comparison.tones.length > 0 && <table className="tbl mt-2"><thead><tr><th>True offset</th><th>Estimated</th><th>Freq error</th><th>Power error</th><th>Within bin tolerance</th></tr></thead>
                <tbody>{a.ground_truth_comparison.tones.map((t, i) => <tr key={i}><td>{fmt.num(t.true_offset_hz, 2)} Hz</td><td>{fmt.num(t.est_offset_hz, 2)} Hz</td><td>{fmt.num(t.freq_error_hz, 3)} Hz</td><td>{fmt.num(t.power_error_db, 3)} dB</td><td>{t.within_bin_tolerance ? <Pill tone="green">yes</Pill> : <Pill tone="red">no</Pill>}</td></tr>)}</tbody></table>}
              {a.ground_truth_comparison.occupancy.length > 0 && <p className="mt-2 text-sm">True duty cycles: {a.ground_truth_comparison.occupancy.map((o) => `${fmt.hz(o.center)} → ${(o.true_duty * 100).toFixed(1)}%`).join(", ")}</p>}
            </Card>
          )}
          {a.alerts_created.length > 0 && <Note tone="warn">Created alert(s): {a.alerts_created.map((x) => `#${x}`).join(", ")} — see Alert Center.</Note>}
          {a.notes.map((n, i) => <Note key={i}>{n}</Note>)}
        </>
      )}
    </Page>
  );
}

import { useEffect, useState } from "react";
import { Card, ErrorBox, Field, KV, Loading, Note, NumInput, Page, Plot } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useApi } from "../lib/hooks";

interface Pt { t: string; value: number | null; missing_reason: string | null; uncertainty: number | null; data_status: string; method: string }
interface Series { metric: string; unit: string; points: Pt[]; summary: Record<string, number> | null; info: { meaning: string; limitation: string; typical_range: number[] } }
interface Cmp { comparison: { t: string; value: number; baseline_median: number | null; robust_z: number | null }[]; method: string }
const METRICS = ["RSRP", "RSRQ", "SINR", "RSSI", "NOISE_FLOOR"];

export default function SignalAnalytics() {
  const { data: cells } = useApi<{ id: number; label: string }[]>("/api/signal/cells");
  const [cell, setCell] = useState<number | null>(null);
  const [metric, setMetric] = useState("SINR");
  useEffect(() => { if (cells?.length && cell === null) setCell(cells[3]?.id ?? cells[0].id); }, [cells, cell]);
  const { data: s, error } = useApi<Series>(cell ? `/api/signal/cells/${cell}/measurements?metric=${metric}` : null, [cell, metric]);
  const { data: cmp } = useApi<Cmp>(cell ? `/api/signal/cells/${cell}/compare?metric=${metric}` : null, [cell, metric]);
  const { data: info } = useApi<Record<string, { unit: string; meaning: string; limitation: string }>>("/api/signal/metrics-info");

  const pts = s?.points ?? [];
  const ok = pts.filter((p) => p.value !== null);
  const missing = pts.filter((p) => p.value === null);
  const [est, setEst] = useState({ serving_rsrp_dbm: -95, i1: -102, i2: -108, n_rb: 50, noise_figure_db: 7, load: 0.6 });
  const [estR, setEstR] = useState<{ analytic: Record<string, number>; estimator_uncertainty: Record<string, { rmse_db: number; estimator_bias_db: number }> } | null>(null);
  const runEst = async () => setEstR(await api.post("/api/signal/estimate", { serving_rsrp_dbm: est.serving_rsrp_dbm, interferer_rsrp_dbm: [est.i1, est.i2], n_rb: est.n_rb, noise_figure_db: est.noise_figure_db, load: est.load, simulate_trials: 60 }));

  return (
    <Page title="Signal Analytics" subtitle="Time series, distributions and baseline comparison of RSRP / RSRQ / SINR / RSSI / noise floor. Each point carries method, uncertainty and data status."
      actions={<>
        <select className="input w-80" value={cell ?? ""} onChange={(e) => setCell(Number(e.target.value))}>{cells?.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}</select>
        <select className="input w-36" value={metric} onChange={(e) => setMetric(e.target.value)}>{METRICS.map((m) => <option key={m}>{m}</option>)}</select>
      </>}>
      <ErrorBox error={error} />
      {!s ? <Loading /> : (
        <>
          <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
            <Card title={`${metric} over time (${s.unit})`} right={<span className="text-xs text-slate-500">{ok.length} samples · {missing.length} missing (shown as gaps)</span>}>
              <Plot height={330} data={[
                { x: ok.map((p) => p.t), y: ok.map((p) => (p.value as number) + (p.uncertainty ?? 0)), mode: "lines", line: { width: 0 }, showlegend: false, hoverinfo: "skip" },
                { x: ok.map((p) => p.t), y: ok.map((p) => (p.value as number) - (p.uncertainty ?? 0)), mode: "lines", line: { width: 0 }, fill: "tonexty", fillcolor: "rgba(56,189,248,0.15)", name: "±1σ measurement uncertainty" },
                { x: pts.map((p) => p.t), y: pts.map((p) => p.value), mode: "lines+markers", marker: { size: 3 }, line: { color: "#38bdf8", width: 1.5 }, name: metric, connectgaps: false },
                { x: missing.map((p) => p.t), y: missing.map(() => s.summary?.min ?? 0), mode: "markers", marker: { symbol: "x", color: "#f43f5e", size: 8 }, name: "missing (null)", text: missing.map((p) => p.missing_reason) },
              ]} layout={{ yaxis: { title: { text: s.unit } }, xaxis: { title: { text: "UTC" } } }} />
            </Card>
            <Card title="Summary statistics">
              {s.summary && <KV rows={[["n", s.summary.n], ["mean", fmt.num(s.summary.mean)], ["median", fmt.num(s.summary.median)], ["std", fmt.num(s.summary.std)], ["robust σ (MAD)", fmt.num(s.summary.robust_sigma)], ["P5 / P95", `${fmt.num(s.summary.p05)} / ${fmt.num(s.summary.p95)}`], ["min / max", `${fmt.num(s.summary.min)} / ${fmt.num(s.summary.max)}`]]} />}
              <div className="mt-3 space-y-2 text-xs text-slate-400"><p><b className="text-slate-300">Meaning.</b> {s.info.meaning}</p><p><b className="text-slate-300">Limitation.</b> {s.info.limitation}</p><p><b className="text-slate-300">Method.</b> {ok[0]?.method}</p></div>
            </Card>
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Distribution">
              <Plot height={260} data={[{ type: "histogram", x: ok.map((p) => p.value), nbinsx: 30, marker: { color: "#6366f1" } }]} layout={{ xaxis: { title: { text: s.unit } }, yaxis: { title: { text: "count" } } }} />
            </Card>
            <Card title="Historical comparison (hour-of-day baseline, robust z)">
              {cmp && <Plot height={260} data={[{ x: cmp.comparison.map((c) => c.t), y: cmp.comparison.map((c) => c.robust_z), type: "bar", marker: { color: cmp.comparison.map((c) => (Math.abs(c.robust_z ?? 0) > 4 ? "#f43f5e" : "#0ea5e9")) } }]}
                layout={{ yaxis: { title: { text: "robust z" } }, shapes: [-4, 4].map((y) => ({ type: "line", xref: "paper", x0: 0, x1: 1, y0: y, y1: y, line: { color: "#f43f5e", dash: "dot" } })) }} />}
              <p className="text-xs text-slate-500">{cmp?.method}. |z| &gt; 4 highlighted. A deviation is an observation to investigate, not an attack.</p>
            </Card>
          </div>
        </>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Measurement calculator (3GPP definitions + estimator uncertainty)">
          <div className="grid grid-cols-3 gap-2">
            <Field label="Serving RSRP dBm"><NumInput value={est.serving_rsrp_dbm} onChange={(v) => setEst({ ...est, serving_rsrp_dbm: v })} /></Field>
            <Field label="Interferer 1 dBm"><NumInput value={est.i1} onChange={(v) => setEst({ ...est, i1: v })} /></Field>
            <Field label="Interferer 2 dBm"><NumInput value={est.i2} onChange={(v) => setEst({ ...est, i2: v })} /></Field>
            <Field label="N RB"><NumInput value={est.n_rb} onChange={(v) => setEst({ ...est, n_rb: v })} /></Field>
            <Field label="Noise figure dB"><NumInput value={est.noise_figure_db} onChange={(v) => setEst({ ...est, noise_figure_db: v })} /></Field>
            <Field label="Load (0-1)"><NumInput step={0.05} value={est.load} onChange={(v) => setEst({ ...est, load: v })} /></Field>
          </div>
          <button className="btn mt-3" onClick={runEst}>Compute</button>
          {estR && <table className="tbl mt-3"><thead><tr><th>Quantity</th><th>Analytic</th><th>Estimator bias</th><th>Estimator RMSE</th></tr></thead>
            <tbody>{["RSRP", "RSSI", "RSRQ", "SINR"].map((k) => <tr key={k}><td>{k}</td><td>{fmt.num(estR.analytic[k])}</td><td>{fmt.num(estR.estimator_uncertainty[k].estimator_bias_db, 3)} dB</td><td>{fmt.num(estR.estimator_uncertainty[k].rmse_db, 3)} dB</td></tr>)}</tbody></table>}
        </Card>
        <Card title="Metric reference">
          <table className="tbl"><thead><tr><th>Metric</th><th>Meaning</th><th>Limitation</th></tr></thead>
            <tbody>{info && Object.entries(info).map(([k, v]) => <tr key={k}><td className="font-semibold">{k} <span className="text-xs text-slate-500">[{v.unit}]</span></td><td className="text-xs">{v.meaning}</td><td className="text-xs text-slate-400">{v.limitation}</td></tr>)}</tbody></table>
          <div className="mt-2"><Note>Device-reported values from different vendors/chipsets are not directly comparable; compare like with like and record the device and calibration.</Note></div>
        </Card>
      </div>
    </Page>
  );
}

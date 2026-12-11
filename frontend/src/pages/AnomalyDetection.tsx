import { useState } from "react";
import { Card, ErrorBox, KV, Loading, Note, Page, Pill, Plot } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface M { tp: number; fp: number; tn: number; fn: number; precision: number; recall: number; f1: number; fpr: number; fnr: number; accuracy: number }
interface Ev { event_detection_rate: number; per_class_detection_rate: Record<string, number>; normal_sequences_with_false_alarm: number; latency_s_median: number | null; latency_s_p90: number | null }
interface Eval {
  available?: boolean; detail?: string;
  model_id: number; algorithm: string; trained_at: string; seed: number; features: string[]; target_fpr_validation: number; selected_detector: string; selection_basis: string;
  dataset: { train: { windows: number; sequences: number }; validation: { windows: number; anomalous_windows: number }; test: { windows: number; anomalous_windows: number; sequences: number }; anomaly_kinds: string[] };
  results: Record<string, { window?: M; ci95?: Record<string, number[]>; event?: Ev; window_raw?: M; threshold?: number; inference_ms_per_window?: number; combined_rules_or_ml?: { window: M; ci95: Record<string, number[]>; event: Ev } }>;
}
interface Row { t: number; score: number; threshold: number; ml_alert: boolean; rules: string[]; RSRP: number | null; SINR: number | null; anomalous_truth: boolean; cell_identity: number; rat: string; cipher: string; predicted_rsrp: number }

export default function AnomalyDetection() {
  const { can } = useAuth();
  const { data: ev, error, reload } = useApi<Eval>("/api/anomaly/latest-evaluation");
  const train = useAction(async (quick: boolean) => { await api.post("/api/anomaly/evaluate", { quick }); reload(); });
  const [kind, setKind] = useState("rogue_cell");
  const [seed, setSeed] = useState(42);
  const st = useAction(() => api.post<{ rows: Row[]; onset: number | null; alert_id: number | null; first_alert_index: number | null; latency_reports: number | null; false_alarm_before_onset: boolean; model: { algorithm: string; threshold: number }; device: string }>("/api/anomaly/stream-demo", { kind, seed, persist_alerts: true }));
  const s = st.result;
  const ci = (x?: number[]) => (x ? `[${fmt.num(x[0], 3)}, ${fmt.num(x[1], 3)}]` : "");
  return (
    <Page title="AI Anomaly Detection" subtitle="Two-layer pipeline: transparent rules first, then unsupervised models (Isolation Forest, LOF, One-Class SVM, robust-z) trained on normal data only. Thresholds come from validation data; metrics come from a held-out test set."
      actions={can("analyst") && <><button className="btn-ghost" disabled={train.busy} onClick={() => train.run(true)}>Quick retrain</button><button className="btn" disabled={train.busy} onClick={() => train.run(false)}>{train.busy ? "Training + evaluating…" : "Full retrain + evaluate"}</button></>}>
      <ErrorBox error={error || train.error} />
      <Note tone="warn">An anomaly score ranks how unusual an observation is. It is not a probability of attack. Every alert starts as an UNCLASSIFIED OBSERVATION until an analyst records a disposition.</Note>
      {ev && ev.available === false && <Note>{ev.detail} {can("analyst") ? "Use “Full retrain + evaluate” above: models are trained on the documented synthetic benchmark (normal data only) and evaluated on a held-out test set; the results are labelled as such." : "An analyst can train the models."}</Note>}
      {!ev ? <Loading /> : ev.available === false ? null : (
        <>
          <Card title="Held-out evaluation (synthetic benchmark)" right={<span className="text-xs text-slate-500">seed {ev.seed} · trained {fmt.utc(ev.trained_at)} · active: rules + {ev.algorithm}</span>}>
            <div className="overflow-x-auto">
              <table className="tbl">
                <thead><tr><th>Detector</th><th>Precision</th><th>Recall</th><th>F1 (95% CI)</th><th>FPR</th><th>FNR</th><th>Event detection</th><th>Latency med / p90 (s)</th><th>Normal seq. w/ false alarm</th></tr></thead>
                <tbody>
                  {Object.entries(ev.results).map(([k, v]) => {
                    const w = k === "rules_only" ? v.window! : v.combined_rules_or_ml!.window;
                    const e = k === "rules_only" ? v.event! : v.combined_rules_or_ml!.event;
                    const c = k === "rules_only" ? v.ci95 : v.combined_rules_or_ml!.ci95;
                    return (
                      <tr key={k} className={k === ev.selected_detector ? "bg-sky-950/40" : ""}>
                        <td className="font-semibold">{k === "rules_only" ? "rules only" : `rules OR ${k}`}{k === ev.selected_detector && <Pill tone="sky">selected</Pill>}</td>
                        <td>{fmt.num(w.precision, 3)}</td><td>{fmt.num(w.recall, 3)}</td><td>{fmt.num(w.f1, 3)} <span className="text-xs text-slate-500">{ci(c?.f1)}</span></td>
                        <td>{fmt.num(w.fpr * 100, 2)}%</td><td>{fmt.num(w.fnr * 100, 1)}%</td><td>{fmt.num(e.event_detection_rate * 100, 0)}%</td>
                        <td>{fmt.num(e.latency_s_median, 1)} / {fmt.num(e.latency_s_p90, 1)}</td><td>{fmt.num(e.normal_sequences_with_false_alarm * 100, 0)}%</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-slate-500">Train {ev.dataset.train.windows.toLocaleString()} windows (normal only) · validation {ev.dataset.validation.windows.toLocaleString()} · test {ev.dataset.test.windows.toLocaleString()} windows ({ev.dataset.test.anomalous_windows.toLocaleString()} anomalous, {ev.dataset.test.sequences} sequences). Thresholds at {ev.target_fpr_validation * 100}% validation FPR, ML alerts need 2 consecutive windows. {ev.selection_basis}. 95% CI: bootstrap over sequences.</p>
          </Card>
          <div className="grid gap-4 lg:grid-cols-3">
            {(() => {
              const w = ev.results[ev.selected_detector].combined_rules_or_ml!.window;
              return <Card title={`Confusion matrix (test): rules OR ${ev.selected_detector}`}>
                <Plot height={260} data={[{ type: "heatmap", z: [[w.fn, w.tp], [w.tn, w.fp]], x: ["pred normal", "pred anomaly"], y: ["true anomaly", "true normal"], colorscale: "Blues", showscale: false, text: [[`FN ${w.fn}`, `TP ${w.tp}`], [`TN ${w.tn}`, `FP ${w.fp}`]], texttemplate: "%{text}" }]} layout={{ margin: { l: 90, r: 10, t: 10, b: 40 } }} />
              </Card>;
            })()}
            <Card title="Per-class event detection rate (selected)">
              <Plot height={260} data={[{ type: "bar", x: Object.keys(ev.results[ev.selected_detector].combined_rules_or_ml!.event.per_class_detection_rate), y: Object.values(ev.results[ev.selected_detector].combined_rules_or_ml!.event.per_class_detection_rate), marker: { color: "#22c55e" } }]} layout={{ yaxis: { range: [0, 1.05], tickformat: ".0%" }, margin: { l: 45, r: 10, t: 10, b: 70 } }} />
            </Card>
            <Card title="Features (window = 5 reports)">
              <div className="flex flex-wrap gap-1">{ev.features.map((f) => <Pill key={f}>{f}</Pill>)}</div>
              <p className="mt-2 text-xs text-slate-400">Residual features compare measurements with the digital-twin prediction at the reported position — a deviation from expected propagation, not a raw threshold.</p>
              <p className="mt-2 text-xs text-slate-400">Noise rises smaller than the interference level are physically masked in interference-limited conditions and lower recall for that class. This is reported, not hidden.</p>
            </Card>
          </div>
        </>
      )}
      <Card title="Streaming demo: score one synthetic test-UE telemetry stream" right={<>
        <select className="input w-44" value={kind} onChange={(e) => setKind(e.target.value)}>{["normal", "rogue_cell", "rat_downgrade", "noise_rise", "rsrp_drop", "pci_conflict"].map((k) => <option key={k}>{k}</option>)}</select>
        <input className="input w-24" type="number" value={seed} onChange={(e) => setSeed(+e.target.value)} />
        <button className="btn" disabled={!can("analyst") || st.busy} onClick={() => st.run()}>Run stream</button></>}>
        <ErrorBox error={st.error} />
        {s && (
          <>
            <div className="mb-2 flex flex-wrap gap-2 text-sm">
              <Pill>device {s.device}</Pill><Pill>model {s.model.algorithm}</Pill>
              <Pill tone={s.onset === null ? "slate" : "amber"}>ground-truth onset: {s.onset ?? "none (normal)"}</Pill>
              <Pill tone={s.first_alert_index === null ? (s.onset === null ? "green" : "red") : s.false_alarm_before_onset ? "red" : "green"}>first alert: {s.first_alert_index ?? "none"}</Pill>
              {s.latency_reports !== null && <Pill tone="sky">latency {s.latency_reports} reports (s)</Pill>}
              {s.alert_id && <Pill tone="amber">alert #{s.alert_id} created</Pill>}
            </div>
            <Plot height={300} data={[
              { x: s.rows.map((r) => r.t), y: s.rows.map((r) => r.score), mode: "lines", name: "ML score", line: { color: "#38bdf8" } },
              { x: s.rows.map((r) => r.t), y: s.rows.map((r) => r.threshold), mode: "lines", name: "threshold", line: { color: "#f59e0b", dash: "dash" } },
              { x: s.rows.filter((r) => r.rules.length).map((r) => r.t), y: s.rows.filter((r) => r.rules.length).map((r) => r.score), mode: "markers", name: "rule hit", marker: { color: "#f43f5e", size: 7 }, text: s.rows.filter((r) => r.rules.length).map((r) => r.rules.join(",")) },
            ]} layout={{ yaxis: { title: { text: "score (ranking)" } }, xaxis: { title: { text: "report index (1 s)" } }, shapes: s.onset !== null ? [{ type: "rect", xref: "x", yref: "paper", x0: s.onset, x1: s.rows[s.rows.length - 1].t, y0: 0, y1: 1, fillcolor: "rgba(244,63,94,0.08)", line: { width: 0 } }] : [] }} />
            <Plot height={240} data={[
              { x: s.rows.map((r) => r.t), y: s.rows.map((r) => r.RSRP), name: "RSRP (dBm)", mode: "lines", line: { color: "#a78bfa" } },
              { x: s.rows.map((r) => r.t), y: s.rows.map((r) => r.predicted_rsrp), name: "digital-twin predicted RSRP", mode: "lines", line: { color: "#a78bfa", dash: "dot" } },
              { x: s.rows.map((r) => r.t), y: s.rows.map((r) => r.SINR), name: "SINR (dB)", mode: "lines", yaxis: "y2", line: { color: "#22c55e" } },
            ]} layout={{ yaxis: { title: { text: "dBm" } }, yaxis2: { overlaying: "y", side: "right", title: { text: "dB" } }, xaxis: { title: { text: "report index" } } }} />
            {s.rows.find((r) => r.rules.length) && <KV rows={[["First rule evidence", s.rows.find((r) => r.rules.length)!.rules.join(", ")], ["Serving identity / RAT / cipher at that time", (() => { const r = s.rows.find((x) => x.rules.length)!; return `${r.cell_identity} / ${r.rat} / ${r.cipher}`; })()]]} />}
          </>
        )}
      </Card>
    </Page>
  );
}

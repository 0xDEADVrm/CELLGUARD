import { Card, ErrorBox, Loading, Note, Page, Pill } from "../components/ui";
import { api, download, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface Check { check: string; passed: boolean; tolerance: unknown; result: unknown; reference: unknown }
interface Val { available?: boolean; detail?: string; sections: Record<string, Record<string, unknown> & { checks?: Check[] }>; summary: { checks: number; passed: number; failed: string[] }; elapsed_s: number; run_at?: string; fast_mode: boolean }
type Err = { n: number; mae: number; rmse: number; bias: number; max_abs: number };

function ErrRow({ name, e, unit }: { name: string; e?: Err; unit: string }) {
  if (!e) return null;
  return <tr><td>{name}</td><td>{e.n}</td><td>{fmt.num(e.mae, 4)} {unit}</td><td>{fmt.num(e.rmse, 4)} {unit}</td><td>{fmt.num(e.bias, 4)} {unit}</td><td>{fmt.num(e.max_abs, 4)} {unit}</td></tr>;
}

export default function Reports() {
  const { can } = useAuth();
  const { data: v, error, reload } = useApi<Val>("/api/reports/validation");
  const run = useAction(async (fast: boolean) => { await api.post(`/api/reports/validation/run?fast=${fast}`); reload(); });
  const s = v?.sections;
  const fft = s?.fft_frequency_power as { frequency_error_hz: Err; power_error_db: Err; bin_spacing_hz: number; conditions: string } | undefined;
  const nf = s?.noise_floor as Record<string, Err> | undefined;
  const lte = s?.lte_measurements as Record<string, Err> & { conditions: string } | undefined;
  const occ = s?.channel_occupancy as { occupancy_error: Err; conditions: string } | undefined;
  const low = s?.fft_low_snr_characterisation as Record<string, { detected_fraction: number; frequency_error_hz: Err }> | undefined;
  return (
    <Page title="Reports" subtitle="Downloadable reports and the reproducible scientific-validation suite (known-answer tests and error statistics).">
      <div className="grid gap-4 md:grid-cols-4">
        <Card title="Alert report"><p className="mb-2 text-xs text-slate-400">Charts, observations, timestamps, scores and statuses.</p><div className="flex gap-2"><button className="btn" onClick={() => download("/api/reports/alerts.pdf", "cellguard-alerts.pdf")}>PDF</button><button className="btn-ghost" onClick={() => download("/api/reports/alerts.csv", "cellguard-alerts.csv")}>CSV</button></div></Card>
        <Card title="Accuracy & evaluation report"><p className="mb-2 text-xs text-slate-400">Detection precision, recall, F1, FPR/FNR, CIs, confusion matrix, latency, plus every scientific validation check with its tolerance.</p><button className="btn" onClick={() => download("/api/reports/evaluation.pdf", "cellguard-accuracy-report.pdf")}>PDF</button></Card>
        <Card title="Forensic case reports"><p className="text-xs text-slate-400">Generated per case (manifest, custody, methodology, limitations, sign-off) in Digital Forensics.</p></Card>
        <Card title="Validation suite"><p className="mb-2 text-xs text-slate-400">Re-run the accuracy checks on this server.</p>{can("analyst") && <div className="flex gap-2"><button className="btn" disabled={run.busy} onClick={() => run.run(true)}>{run.busy ? "Running…" : "Quick run"}</button><button className="btn-ghost" disabled={run.busy} onClick={() => run.run(false)}>Full run</button></div>}</Card>
      </div>
      <ErrorBox error={error || run.error} />
      {v && v.available === false && <Note>{v.detail} {can("analyst") ? "Use “Quick run” or “Full run” above to measure accuracy on this server." : "An analyst can run it."}</Note>}
      {!v ? <Loading /> : v.available === false ? null : (
        <>
          <Card title="Scientific validation summary" right={<><Pill tone={v.summary.failed.length ? "red" : "green"}>{v.summary.passed}/{v.summary.checks} checks passed</Pill><span className="text-xs text-slate-500">{v.fast_mode ? "quick" : "full"} run · {fmt.utc(v.run_at)} · {fmt.num(v.elapsed_s, 1)} s</span></>}>
            <div className="overflow-x-auto"><table className="tbl"><thead><tr><th>Section</th><th>Check</th><th>Result</th><th>Tolerance</th><th>Measured</th><th>Reference</th></tr></thead>
              <tbody>{Object.entries(v.sections).flatMap(([sec, d]) => (d.checks ?? []).map((c, i) => (
                <tr key={sec + i}><td className="text-xs text-slate-400">{sec}</td><td>{c.check}</td><td>{c.passed ? <Pill tone="green">pass</Pill> : <Pill tone="red">fail</Pill>}</td><td className="text-xs">{String(c.tolerance)}</td>
                  <td className="mono">{typeof c.result === "number" ? c.result.toPrecision(6) : typeof c.result === "object" ? `rmse ${fmt.num((c.result as Err).rmse, 4)}` : String(c.result)}</td><td className="mono">{typeof c.reference === "number" ? c.reference.toPrecision(6) : String(c.reference)}</td></tr>)))}</tbody></table></div>
          </Card>
          <Card title="Estimation error statistics (MAE / RMSE against ground truth)">
            <table className="tbl"><thead><tr><th>Estimator</th><th>n</th><th>MAE</th><th>RMSE</th><th>Bias</th><th>Max |error|</th></tr></thead>
              <tbody>
                <ErrRow name="Tone frequency (high SNR, Hann ratio interpolation)" e={fft?.frequency_error_hz} unit="Hz" />
                <ErrRow name="Tone power (main-lobe integration)" e={fft?.power_error_db} unit="dB" />
                {low && Object.entries(low).map(([k, x]) => <ErrRow key={k} name={`Tone frequency at ${k.replace("peak_snr_", "peak SNR ")} (detected ${(x.detected_fraction * 100).toFixed(0)}%)`} e={x.frequency_error_hz} unit="Hz" />)}
                {nf && Object.entries(nf).filter(([k]) => k !== "checks").map(([k, e]) => <ErrRow key={k} name={`Noise floor — ${k}`} e={e} unit="dB" />)}
                <ErrRow name="Channel occupancy (duty cycle)" e={occ?.occupancy_error} unit="" />
                {lte && ["RSRP", "RSSI", "RSRQ", "SINR"].map((k) => <ErrRow key={k} name={`${k} resource-grid estimator vs 3GPP definition`} e={lte[k]} unit="dB" />)}
              </tbody></table>
            <div className="mt-2 space-y-1 text-xs text-slate-500"><p>FFT: {fft?.conditions}; bin spacing {fmt.num(fft?.bin_spacing_hz, 2)} Hz.</p><p>Occupancy: {occ?.conditions}.</p><p>LTE: {lte?.conditions}.</p></div>
          </Card>
          <Note tone="warn">These figures measure the estimators against synthetic ground truth and published reference values. They do not claim field accuracy. Field use needs calibration against a trusted reference instrument and authorized ground-truth datasets.</Note>
        </>
      )}
    </Page>
  );
}

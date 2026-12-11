import { useEffect, useState } from "react";
import { CircleMarker, MapContainer, Polygon, Polyline, TileLayer, Tooltip, useMap, useMapEvents } from "react-leaflet";
import { Card, DataStatus, ErrorBox, Field, KV, Loading, Note, NumInput, Page, Pill, Plot, Stat } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useAction, useApi } from "../lib/hooks";

const TILE = import.meta.env.VITE_TILE_URL ?? "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";
type LL = [number, number];
interface Sensor { id: number; label: string; lat: number; lon: number; height_m: number }
interface Det { detected: boolean; method: string; z: number; rise_db: number; inband_snr_db: number; band_power_dbm: number; coherence?: number; coherence_threshold?: number; freqs_mhz: number[]; psd_dbm_hz: number[] }
interface PerSensor { sensor: Sensor; distance_m?: number; rx_power_dbm?: number; true_inband_snr_db?: number; clock_error_ns?: number; true_bearing_deg?: number; detection?: Det }
interface Tdoa { sensor: number; ref: number; tdoa_ns: number; true_tdoa_ns?: number; crlb_ns?: number; multipath_spread_ns?: number; sigma_total_ns?: number; coherence?: number; corr_lags_ns?: number[]; corr?: number[]; range_difference_m?: number }
interface Ellipse { semi_major_m: number; semi_minor_m: number; major_axis_azimuth_deg: number; drms_m: number; cep50_m: number }
interface Estimate { lat: number; lon: number; ellipse: Ellipse; ellipse_latlon: LL[]; quality: string; notes: string[]; chi2: number; dof: number; p_value: number | null; alternatives: { lat: number; lon: number; ellipse_latlon: LL[]; separation_m: number; chi2: number }[]; converged_from: string; p0_dbm_at_1m: number | null; algo_version: string }
interface Result {
  status: string; message?: string; per_sensor: PerSensor[]; detected_sensors: number[]; energy_detected_sensors?: number[];
  measurements?: { reference_sensor: number; tdoa: Tdoa[]; rss: { sensor: number; rss_dbm: number; sigma_db: number }[]; aoa: { sensor: number; bearing_deg: number; sigma_deg: number }[]; rss_model?: string };
  estimate?: Estimate; error?: { horizontal_error_m: number; truth_inside_95_ellipse: boolean; crlb_drms_m: number; best_candidate_error_m: number };
  overlays?: { hyperbolas: { sensor: number; ref: number; latlon: LL[] }[]; bearings: { sensor: number; bearing_deg: number; latlon: LL[] }[] };
  truth?: { lat: number; lon: number; tx_power_dbm: number; bandwidth_hz: number; height_m: number }; parameters?: Record<string, unknown>;
}
interface Run { id: number; created_at: string; created_by: string; mode: string; emitter_kind: string | null; status: string; quality: string | null; error_m: number | null; semi_major_95_m: number | null; data_status: string; alert_ids: number[]; result?: Result; params?: Record<string, unknown>; safety?: string }
interface Study { trials: number; localized: number; rmse_m: number | null; median_m: number | null; p90_m: number | null; mean_crlb_drms_m: number | null; ellipse_coverage_95: number | null; ambiguous_fraction: number | null; errors_m: number[]; multipath: string }
interface Presets { emitters: Record<string, { label: string; tx_power_dbm: number; bandwidth_hz: number; height_m: number }>; multipath: string[]; safety: string }

const QTONE: Record<string, "green" | "amber" | "red" | "sky"> = { good: "green", ambiguous: "amber", inconsistent: "red", weak: "amber" };

function Fit({ pts }: { pts: LL[] }) {
  const map = useMap();
  useEffect(() => { if (pts.length) map.fitBounds(pts, { padding: [40, 40] }); }, [JSON.stringify(pts)]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}
function Picker({ onPick }: { onPick: (ll: LL) => void }) {
  useMapEvents({ click: (e) => onPick([e.latlng.lat, e.latlng.lng]) });
  return null;
}

export default function SourceLocalization() {
  const { can } = useAuth();
  const { data: presets } = useApi<Presets>("/api/localization/presets");
  const { data: sensors } = useApi<Sensor[]>("/api/localization/sensors");
  const { data: runs, reload } = useApi<Run[]>("/api/localization/runs?limit=15");
  const [kind, setKind] = useState("rogue_base_station");
  const [place, setPlace] = useState<LL | null>(null);
  const [sync, setSync] = useState(20);
  const [useAoa, setUseAoa] = useState(true);
  const [aoaSig, setAoaSig] = useState(5);
  const [useRss, setUseRss] = useState(true);
  const [mp, setMp] = useState("flat");
  const [nSens, setNSens] = useState(3);
  const [seed, setSeed] = useState(1);
  const [showTruth, setShowTruth] = useState(false);
  const [run, setRun] = useState<Run | null>(null);
  const go = useAction(async () => {
    const r = await api.post<Run>("/api/localization/scenario", {
      kind, seed, sync_sigma_ns: sync, aoa_sigma_deg: useAoa ? aoaSig : null, use_rss: useRss, multipath: mp, n_sensors: nSens,
      ...(place ? { emitter_lat: place[0], emitter_lon: place[1] } : {}),
    });
    setRun(r); setShowTruth(false); reload(); return r;
  });
  const study = useAction(async () => api.post<Study>("/api/localization/accuracy-study", { trials: 30, multipath: mp, sync_sigma_ns: sync, aoa_sigma_deg: useAoa ? aoaSig : null, use_rss: useRss, kind }));
  const openRun = async (id: number) => setRun(await api.get<Run>(`/api/localization/runs/${id}`));

  const res = run?.result;
  const est = res?.estimate;
  const used = new Set(res?.per_sensor.map((p) => p.sensor.label));
  const fitPts: LL[] = res ? [...res.per_sensor.map((p) => [p.sensor.lat, p.sensor.lon] as LL), ...(est ? est.ellipse_latlon : [])] : (sensors ?? []).map((s) => [s.lat, s.lon] as LL);

  return (
    <Page title="Source Localization (Reverse Signal Tracing)"
      subtitle="When towers detect an anomalous transmitter, trace the signal back to its source: detect at each tower monitor, measure TDOA (GCC-PHAT), RSS and bearing, then solve for position with a 95 % uncertainty ellipse.">
      <Note tone="warn">{presets?.safety ?? "Receive-only analysis of synthetic or authorized measurements."} All bundled scenarios are SIMULATED; nothing is transmitted. With ≥3 registered fixed SDR sensors, live power rises are localized automatically (RSS estimate, see Live Monitor and the Alert Center).</Note>
      <div className="grid gap-4 xl:grid-cols-[360px_1fr]">
        <Card title="Scenario">
          <div className="space-y-3">
            <Field label="Anomalous emitter type">
              <select className="input" value={kind} onChange={(e) => setKind(e.target.value)}>
                {presets && Object.entries(presets.emitters).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
            </Field>
            {presets && <div className="text-[11px] text-slate-400">EIRP {presets.emitters[kind]?.tx_power_dbm} dBm · bandwidth {(presets.emitters[kind]?.bandwidth_hz / 1e6).toFixed(1)} MHz · height {presets.emitters[kind]?.height_m} m</div>}
            <Field label="Emitter position" hint="Click the map to place it, or leave random. Hidden from the solver.">
              <div className="flex items-center gap-2 text-xs">{place ? <span className="mono">{place[0].toFixed(5)}, {place[1].toFixed(5)}</span> : <span className="text-slate-400">random (seeded)</span>}{place && <button className="btn-ghost" onClick={() => setPlace(null)}>clear</button>}</div>
            </Field>
            <div className="grid grid-cols-2 gap-2">
              <Field label="Tower monitors"><NumInput value={nSens} min={3} max={8} onChange={setNSens} /></Field>
              <Field label="Seed"><NumInput value={seed} min={0} onChange={setSeed} /></Field>
              <Field label="Clock sync σ (ns)" hint="GPS-disciplined ≈ 10–50"><NumInput value={sync} min={0} max={1000} onChange={setSync} /></Field>
              <Field label="Multipath"><select className="input" value={mp} onChange={(e) => setMp(e.target.value)}>{(presets?.multipath ?? ["flat"]).map((m) => <option key={m}>{m}</option>)}</select></Field>
            </div>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={useAoa} onChange={(e) => setUseAoa(e.target.checked)} /> Bearings (simulated DF, σ°)<input className="input w-20" type="number" value={aoaSig} min={0.5} max={30} step={0.5} disabled={!useAoa} onChange={(e) => setAoaSig(parseFloat(e.target.value))} /></label>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={useRss} onChange={(e) => setUseRss(e.target.checked)} /> Received signal strength</label>
            {can("analyst") ? (
              <div className="flex flex-wrap gap-2">
                <button className="btn" disabled={go.busy} onClick={() => go.run()}>{go.busy ? "Detecting & tracing…" : "Detect → trace source"}</button>
                <button className="btn-ghost" disabled={study.busy} onClick={() => study.run()}>{study.busy ? "Running 30 trials…" : "Accuracy study"}</button>
              </div>
            ) : <Note>Analyst role required to run scenarios.</Note>}
            <ErrorBox error={go.error ?? study.error} />
          </div>
        </Card>
        <div className="card h-[560px] p-0">
          {!sensors ? <Loading /> : (
            <MapContainer center={[12.97, 77.59]} zoom={14} className="h-full w-full rounded-xl">
              <TileLayer url={TILE} attribution="&copy; OpenStreetMap contributors" />
              <Fit pts={fitPts} />
              <Picker onPick={setPlace} />
              {sensors.filter((s) => !used.has(s.label)).map((s) => <CircleMarker key={s.id} center={[s.lat, s.lon]} radius={4} pathOptions={{ color: "#475569", fillColor: "#475569", fillOpacity: 0.8 }}><Tooltip>{s.label}</Tooltip></CircleMarker>)}
              {res?.overlays?.hyperbolas.map((h, i) => <Polyline key={`h${i}`} positions={h.latlon} pathOptions={{ color: "#38bdf8", weight: 2, opacity: 0.8 }}><Tooltip sticky>TDOA hyperbola: {res.per_sensor[h.sensor].sensor.label} − {res.per_sensor[h.ref].sensor.label}</Tooltip></Polyline>)}
              {res?.overlays?.bearings.map((b, i) => <Polyline key={`b${i}`} positions={b.latlon} pathOptions={{ color: "#a78bfa", weight: 1.5, dashArray: "6 4" }}><Tooltip sticky>Bearing {b.bearing_deg.toFixed(1)}° from {res.per_sensor[b.sensor].sensor.label}</Tooltip></Polyline>)}
              {est?.alternatives.map((a, i) => <Polygon key={`a${i}`} positions={a.ellipse_latlon} pathOptions={{ color: "#f59e0b", dashArray: "4 4", fillOpacity: 0.08 }}><Tooltip sticky>Alternative candidate ({a.separation_m.toFixed(0)} m away, χ² {a.chi2.toFixed(2)})</Tooltip></Polygon>)}
              {est && <Polygon positions={est.ellipse_latlon} pathOptions={{ color: "#ef4444", fillColor: "#ef4444", fillOpacity: 0.15 }}><Tooltip sticky>95 % confidence region</Tooltip></Polygon>}
              {est && <CircleMarker center={[est.lat, est.lon]} radius={7} pathOptions={{ color: "#fff", fillColor: "#ef4444", fillOpacity: 1 }}><Tooltip permanent direction="right" offset={[12, 0]}>Estimated source</Tooltip></CircleMarker>}
              {res?.per_sensor.map((p, i) => <CircleMarker key={`s${i}`} center={[p.sensor.lat, p.sensor.lon]} radius={8} pathOptions={{ color: "#e2e8f0", weight: 2, fillColor: res.detected_sensors.includes(i) ? "#22c55e" : "#64748b", fillOpacity: 0.95 }}><Tooltip permanent direction="bottom">{p.sensor.label}{i === res.measurements?.reference_sensor ? " (ref)" : ""}</Tooltip></CircleMarker>)}
              {showTruth && res?.truth && <CircleMarker center={[res.truth.lat, res.truth.lon]} radius={6} pathOptions={{ color: "#facc15", fillColor: "#facc15", fillOpacity: 1 }}><Tooltip permanent direction="right">ground truth</Tooltip></CircleMarker>}
              {place && !res && <CircleMarker center={place} radius={5} pathOptions={{ color: "#facc15", dashArray: "2 2" }} />}
            </MapContainer>
          )}
        </div>
      </div>

      {res && run && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <Stat label="Status" value={res.status === "localized" ? "localized" : "not localizable"} tone={res.status === "localized" ? "good" : "warn"} hint={<>run #{run.id} · <DataStatus s={run.data_status} /></>} />
            <Stat label="Detected at" value={`${res.detected_sensors.length} / ${res.per_sensor.length}`} hint="tower monitors" />
            {est && <Stat label="95 % ellipse" value={`${est.ellipse.semi_major_m.toFixed(0)} × ${est.ellipse.semi_minor_m.toFixed(0)} m`} hint={`CEP50 ≈ ${est.ellipse.cep50_m.toFixed(0)} m · DRMS ${est.ellipse.drms_m.toFixed(0)} m`} />}
            {est && <Stat label="Quality" value={<Pill tone={QTONE[est.quality] ?? "sky"}>{est.quality}</Pill>} hint={est.dof > 0 ? `χ² ${est.chi2.toFixed(2)} (dof ${est.dof}, p ${est.p_value?.toFixed(3)})` : "exactly determined"} />}
            {res.error && <Stat label="Error vs ground truth" value={showTruth ? `${res.error.horizontal_error_m.toFixed(1)} m` : "hidden"} tone={showTruth ? (res.error.truth_inside_95_ellipse ? "good" : "warn") : "default"}
              hint={<button className="text-sky-400 underline" onClick={() => setShowTruth(!showTruth)}>{showTruth ? "hide truth" : "reveal (synthetic only)"}</button>} />}
          </div>
          {res.message && <Note tone="warn">{res.message}</Note>}
          {est?.notes.map((n, i) => <Note key={i} tone="warn">{n}</Note>)}
          {showTruth && res.error && <Note>Truth {res.error.truth_inside_95_ellipse ? "is" : "is NOT"} inside the 95 % ellipse; CRLB (√trace) at the true position {res.error.crlb_drms_m.toFixed(1)} m. A single run can fall outside the ellipse about 5 % of the time; use the accuracy study for statistics.</Note>}

          <div className="grid gap-4 xl:grid-cols-2">
            <Card title="1 · Detection at each tower monitor" right={<DataStatus s="SIMULATED" />}>
              <div className="overflow-x-auto"><table className="tbl"><thead><tr><th>Tower</th><th>Distance</th><th>Rx power</th><th>In-band SNR (est.)</th><th>Method</th><th>Statistic</th></tr></thead><tbody>
                {res.per_sensor.map((p, i) => <tr key={i}><td>{p.sensor.label}</td><td>{p.distance_m ? `${(p.distance_m / 1000).toFixed(2)} km` : "—"}</td><td>{p.rx_power_dbm != null ? `${p.rx_power_dbm.toFixed(1)} dBm` : "—"}</td><td>{p.detection ? `${p.detection.inband_snr_db.toFixed(1)} dB` : "—"}</td>
                  <td>{p.detection ? <Pill tone={p.detection.method === "not detected" ? "slate" : "green"}>{p.detection.method}</Pill> : "—"}</td>
                  <td className="text-xs">{p.detection ? (p.detection.method === "band energy" ? `z = ${p.detection.z.toFixed(1)} (thr 6)` : p.detection.coherence != null ? `γ = ${p.detection.coherence.toFixed(3)} (thr ${p.detection.coherence_threshold?.toFixed(3)})` : "—") : "—"}</td></tr>)}
              </tbody></table></div>
              {res.per_sensor[0]?.detection && <Plot height={220} data={res.per_sensor.map((p) => ({ x: p.detection!.freqs_mhz, y: p.detection!.psd_dbm_hz, type: "scatter", mode: "lines", name: p.sensor.label, line: { width: 1 } }))}
                layout={{ xaxis: { title: "offset [MHz]" }, yaxis: { title: "PSD [dBm/Hz]" }, margin: { t: 10 } }} />}
              <p className="mt-1 text-[11px] text-slate-500">Strongest site: band-energy test against the guard-band noise floor (z &gt; 6). Others: coherent detection by cross-correlation with it (analytic threshold for P_fa = 10⁻⁶), which works far below the visible noise floor.</p>
            </Card>
            <Card title="2 · Time difference of arrival (band-limited GCC-PHAT)">
              {res.measurements?.tdoa.length ? (
                <>
                  <Plot height={220} data={res.measurements.tdoa.map((t) => ({ x: t.corr_lags_ns, y: t.corr, type: "scatter", mode: "lines", name: `${res.per_sensor[t.sensor].sensor.label} − ref` }))}
                    layout={{ xaxis: { title: "lag [ns]" }, yaxis: { title: "normalised correlation" }, margin: { t: 10 } }} />
                  <table className="tbl"><thead><tr><th>Pair</th><th>TDOA</th><th>Range diff.</th><th>CRLB</th><th>Multipath spread</th><th>σ total</th>{showTruth && <th>Error</th>}</tr></thead><tbody>
                    {res.measurements.tdoa.map((t, i) => <tr key={i}><td>{res.per_sensor[t.sensor].sensor.label} − {res.per_sensor[t.ref].sensor.label}</td><td>{t.tdoa_ns.toFixed(1)} ns</td><td>{t.range_difference_m?.toFixed(1)} m</td><td>{t.crlb_ns?.toFixed(2)} ns</td><td>{t.multipath_spread_ns?.toFixed(1)} ns</td><td>{t.sigma_total_ns?.toFixed(1)} ns</td>{showTruth && <td>{t.true_tdoa_ns != null ? `${(t.tdoa_ns - t.true_tdoa_ns).toFixed(1)} ns` : "—"}</td>}</tr>)}
                  </tbody></table>
                  <p className="mt-1 text-[11px] text-slate-500">σ total = √(CRLB² + multipath spread² + 2·σ_sync²). 1 ns ≈ 0.3 m of range difference. Timing synchronisation, not SNR, usually dominates.</p>
                </>
              ) : <p className="text-sm text-slate-400">No TDOA pairs.</p>}
            </Card>
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            <Card title="3 · RSS & bearing measurements">
              <KV rows={[
                ["RSS model", res.measurements?.rss_model ?? "—"],
                ["Estimated P0 (EIRP-equivalent at 1 m)", est?.p0_dbm_at_1m != null ? `${est.p0_dbm_at_1m.toFixed(1)} dBm` : "not estimated"],
                ...(res.measurements?.rss ?? []).map((r) => [`RSS @ ${res.per_sensor[r.sensor].sensor.label}`, `${r.rss_dbm.toFixed(1)} dBm ± ${r.sigma_db} dB`] as [string, string]),
                ...(res.measurements?.aoa ?? []).map((a) => [`Bearing @ ${res.per_sensor[a.sensor].sensor.label}`, `${a.bearing_deg.toFixed(1)}° ± ${a.sigma_deg}° (simulated DF)`] as [string, string]),
              ]} />
            </Card>
            <Card title="4 · Position estimate & method">
              {est ? <KV rows={[
                ["Estimated source", <span className="mono">{est.lat.toFixed(6)}, {est.lon.toFixed(6)}</span>],
                ["95 % ellipse", `${est.ellipse.semi_major_m.toFixed(1)} m × ${est.ellipse.semi_minor_m.toFixed(1)} m, major axis ${est.ellipse.major_axis_azimuth_deg.toFixed(0)}°`],
                ["Alternatives", est.alternatives.length ? `${est.alternatives.length} (see amber ellipse)` : "none"],
                ["Estimator", `multi-start Levenberg–Marquardt ML (best start: ${est.converged_from}); v${est.algo_version}`],
                ["Consistency", est.dof > 0 ? `χ² = ${est.chi2.toFixed(2)}, dof ${est.dof}, p = ${est.p_value?.toFixed(3)}` : "0 dof: no check possible"],
                ["Linked alerts", run.alert_ids.length ? run.alert_ids.map((a) => `#${a}`).join(", ") : "none"],
              ]} /> : <p className="text-sm text-slate-400">{res.message}</p>}
            </Card>
          </div>
        </>
      )}

      {study.result && (
        <Card title={`Accuracy study · ${study.result.trials} random emitter positions · ${study.result.multipath}`} right={<DataStatus s="SIMULATED" />}>
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <Stat label="Localized" value={`${study.result.localized}/${study.result.trials}`} />
            <Stat label="RMSE" value={fmt.num(study.result.rmse_m, 1) + " m"} />
            <Stat label="Median" value={fmt.num(study.result.median_m, 1) + " m"} />
            <Stat label="90th pct" value={fmt.num(study.result.p90_m, 1) + " m"} />
            <Stat label="Mean CRLB" value={fmt.num(study.result.mean_crlb_drms_m, 1) + " m"} hint="theoretical floor" />
            <Stat label="95 % ellipse coverage" value={study.result.ellipse_coverage_95 != null ? `${(study.result.ellipse_coverage_95 * 100).toFixed(0)} %` : "—"} hint="ideal ≈ 95 %" tone={study.result.ellipse_coverage_95 != null && study.result.ellipse_coverage_95 >= 0.9 ? "good" : "warn"} />
          </div>
          <Plot height={240} data={[{ x: [...study.result.errors_m].sort((a, b) => a - b), y: study.result.errors_m.map((_, i) => (i + 1) / study.result!.errors_m.length), type: "scatter", mode: "lines", line: { shape: "hv" }, name: "error CDF" }]}
            layout={{ xaxis: { title: "horizontal error [m]", type: "log" }, yaxis: { title: "CDF", range: [0, 1] }, margin: { t: 10 } }} />
        </Card>
      )}

      <Card title="Recent runs">
        {!runs ? <Loading /> : <div className="overflow-x-auto"><table className="tbl"><thead><tr><th>#</th><th>UTC</th><th>Mode</th><th>Emitter</th><th>Status</th><th>Quality</th><th>95 % semi-major</th><th>Error</th><th /></tr></thead><tbody>
          {runs.map((r) => <tr key={r.id}><td>{r.id}</td><td className="text-xs">{fmt.utc(r.created_at)}</td><td>{r.mode}</td><td>{r.emitter_kind ?? "—"}</td><td>{r.status}</td><td>{r.quality ? <Pill tone={QTONE[r.quality] ?? "sky"}>{r.quality}</Pill> : "—"}</td><td>{r.semi_major_95_m != null ? `${r.semi_major_95_m.toFixed(0)} m` : "—"}</td><td>{r.error_m != null ? `${r.error_m.toFixed(1)} m` : "—"}</td><td><button className="btn-ghost" onClick={() => openRun(r.id)}>open</button></td></tr>)}
        </tbody></table></div>}
      </Card>
      <Card title="How it works & limits">
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-300">
          <li><b>TDOA</b>: the same signal reaches each tower at a different time; each time difference defines a hyperbola. Two hyperbolas (three towers) intersect at the source, sometimes at two points (reported as an alternative).</li>
          <li><b>Bearings / RSS</b> add independent information and usually resolve that ambiguity; RSS is weak (shadowing σ ≈ 6 dB) and only nudges the fix.</li>
          <li>The ellipse comes from the Fisher information of the measurements; validation shows ≈ 95 % coverage under the modelled errors. Unmodelled NLOS bias makes it optimistic: the χ² test flags this when measurements disagree.</li>
          <li>Accuracy is limited mainly by receiver time synchronisation (≈ 0.3 m per ns) and multipath, not by SNR.</li>
          <li>A located transmitter is an investigative lead. Identification of any person requires lawful process and independent evidence.</li>
        </ul>
      </Card>
    </Page>
  );
}

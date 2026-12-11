import { useEffect, useState } from "react";
import { Card, ErrorBox, Field, KV, Note, NumInput, Page, Pill, Plot } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";

interface LB { path_loss_db: number; polarization_loss_db: number; plf: number; received_power_dbm: number; noise_power_dbm: number; interference_power_dbm: number | null; snr_db: number; sinr_db: number; shannon_capacity_mbps: number; warnings: string[]; model_info: { name: string; valid: string; sigma_db: number } }
const MODELS = ["fspl", "log_distance", "two_ray", "okumura_hata", "cost231_hata", "uma_38901"];
const COLORS: Record<string, string> = { fspl: "#94a3b8", log_distance: "#f59e0b", two_ray: "#22c55e", okumura_hata: "#e879f9", cost231_hata: "#38bdf8", uma_38901: "#f43f5e" };

export default function RFSimulator() {
  const [p, setP] = useState({ tx_power_dbm: 43, tx_gain_dbi: 17, rx_gain_dbi: 0, d_km: 1.0, f_mhz: 1842.5, model: "cost231_hata", h_bs_m: 30, h_ms_m: 1.5, exponent: 3.5, cable_loss_db: 2, bandwidth_hz: 10e6, noise_figure_db: 7, fading_margin_db: 0, los: false, environment: "urban_small" });
  const [tx, setTx] = useState(90);
  const [rx, setRx] = useState(90);
  const [intf, setIntf] = useState<{ d_km: number; tx_power_dbm: number }[]>([{ d_km: 2.2, tx_power_dbm: 43 }]);
  const lb = useAction((b: object) => api.post<LB>("/api/rf/link-budget", b));
  const curve = useAction((b: object) => api.post<{ d_km: number[]; curves: Record<string, number[]>; warnings: Record<string, string[]> }>("/api/rf/path-loss-curve", b));
  const [mp, setMp] = useState({ profile: "itu_ped_a", speed_kmh: 30, k_factor_db: null as number | null, two_path_delay_us: 1, two_path_gain_db: -3, two_path_phase_deg: 180 });
  const fad = useAction((b: object) => api.post<{ frequency_response: { freq_hz: number[]; gain_db: number[]; rms_delay_spread_ns: number; coherence_bw_hz_50pct: number }; doppler_hz: number; time_s: number[]; envelope_db: number[]; envelope_stats: Record<string, number>; two_path: { freq_hz: number[]; gain_db: number[]; notch_spacing_hz: number } }>("/api/rf/multipath", b));
  const { data: models } = useApi<Record<string, { name: string; valid: string; sigma_db: number }>>("/api/rf/models");

  const body = { ...p, tx_pol: { kind: "linear", angle_deg: tx }, rx_pol: { kind: "linear", angle_deg: rx }, interferers: intf };
  useEffect(() => { const t = setTimeout(() => lb.run(body), 250); return () => clearTimeout(t); }, [JSON.stringify(body)]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { curve.run({ f_mhz: p.f_mhz, h_bs_m: p.h_bs_m, h_ms_m: p.h_ms_m, d_min_km: 0.05, d_max_km: 20, models: MODELS, exponent: p.exponent }); }, [p.f_mhz, p.h_bs_m, p.h_ms_m, p.exponent]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { fad.run({ ...mp, f_mhz: p.f_mhz, bandwidth_hz: p.bandwidth_hz, seed: 3 }); }, [JSON.stringify(mp), p.f_mhz, p.bandwidth_hz]); // eslint-disable-line react-hooks/exhaustive-deps
  const set = (k: keyof typeof p) => (v: number) => setP({ ...p, [k]: v });
  const r = lb.result;

  return (
    <Page title="RF Simulator" subtitle="Mathematical link-budget, path-loss, interference and multipath models. All outputs are SIMULATED; nothing is transmitted.">
      <div className="grid gap-4 xl:grid-cols-[420px_1fr]">
        <Card title="Link parameters">
          <div className="grid grid-cols-2 gap-2">
            <Field label="Model"><select className="input" value={p.model} onChange={(e) => setP({ ...p, model: e.target.value })}>{MODELS.map((m) => <option key={m} value={m}>{models?.[m]?.name ?? m}</option>)}</select></Field>
            <Field label="Environment"><select className="input" value={p.environment} onChange={(e) => setP({ ...p, environment: e.target.value })}>{["urban_small", "urban_large", "suburban", "rural", "metropolitan"].map((m) => <option key={m}>{m}</option>)}</select></Field>
            <Field label="Frequency MHz"><NumInput value={p.f_mhz} onChange={set("f_mhz")} /></Field>
            <Field label="Distance km"><NumInput step={0.1} value={p.d_km} onChange={set("d_km")} /></Field>
            <Field label="Tx power dBm"><NumInput value={p.tx_power_dbm} onChange={set("tx_power_dbm")} /></Field>
            <Field label="Tx / Rx gain dBi"><div className="flex gap-1"><NumInput value={p.tx_gain_dbi} onChange={set("tx_gain_dbi")} /><NumInput value={p.rx_gain_dbi} onChange={set("rx_gain_dbi")} /></div></Field>
            <Field label="BS / MS height m"><div className="flex gap-1"><NumInput value={p.h_bs_m} onChange={set("h_bs_m")} /><NumInput step={0.5} value={p.h_ms_m} onChange={set("h_ms_m")} /></div></Field>
            <Field label="Path-loss exponent n"><NumInput step={0.1} value={p.exponent} onChange={set("exponent")} /></Field>
            <Field label="Bandwidth MHz"><NumInput value={p.bandwidth_hz / 1e6} onChange={(v) => setP({ ...p, bandwidth_hz: v * 1e6 })} /></Field>
            <Field label="Noise figure dB"><NumInput value={p.noise_figure_db} onChange={set("noise_figure_db")} /></Field>
            <Field label="Cable loss dB"><NumInput value={p.cable_loss_db} onChange={set("cable_loss_db")} /></Field>
            <Field label="Fading margin dB"><NumInput value={p.fading_margin_db} onChange={set("fading_margin_db")} /></Field>
          </div>
          <div className="mt-3"><span className="label">Antenna orientation (linear polarization)</span>
            <div className="text-xs text-slate-400">Tx {tx}° · Rx {rx}° · mismatch {Math.abs(tx - rx)}°</div>
            <input type="range" min={0} max={180} value={tx} onChange={(e) => setTx(+e.target.value)} className="w-full" />
            <input type="range" min={0} max={180} value={rx} onChange={(e) => setRx(+e.target.value)} className="w-full" />
          </div>
          <div className="mt-3"><span className="label">Co-channel interferers</span>
            {intf.map((it, i) => <div key={i} className="mb-1 flex gap-1"><NumInput step={0.1} value={it.d_km} onChange={(v) => setIntf(intf.map((x, j) => (j === i ? { ...x, d_km: v } : x)))} /><NumInput value={it.tx_power_dbm} onChange={(v) => setIntf(intf.map((x, j) => (j === i ? { ...x, tx_power_dbm: v } : x)))} /><button className="btn-ghost" onClick={() => setIntf(intf.filter((_, j) => j !== i))}>✕</button></div>)}
            <button className="btn-ghost" onClick={() => setIntf([...intf, { d_km: 3, tx_power_dbm: 43 }])}>+ interferer (km, dBm)</button>
          </div>
        </Card>
        <div className="space-y-4">
          <ErrorBox error={lb.error} />
          {r && (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <div className="card"><div className="label">Path loss</div><div className="text-2xl font-semibold">{fmt.num(r.path_loss_db, 1)} dB</div><div className="text-xs text-slate-500">σ shadowing ≈ {r.model_info.sigma_db} dB</div></div>
              <div className="card"><div className="label">Received power</div><div className="text-2xl font-semibold">{fmt.num(r.received_power_dbm, 1)} dBm</div><div className="text-xs text-slate-500">polarization loss {fmt.num(r.polarization_loss_db, 2)} dB (PLF {fmt.num(r.plf, 3)})</div></div>
              <div className="card"><div className="label">SNR / SINR</div><div className="text-2xl font-semibold">{fmt.num(r.snr_db, 1)} / {fmt.num(r.sinr_db, 1)} dB</div><div className="text-xs text-slate-500">noise {fmt.num(r.noise_power_dbm, 1)} dBm{r.interference_power_dbm !== null && ` · I ${fmt.num(r.interference_power_dbm, 1)} dBm`}</div></div>
              <div className="card"><div className="label">Shannon bound</div><div className="text-2xl font-semibold">{fmt.num(r.shannon_capacity_mbps, 1)} Mb/s</div><div className="text-xs text-slate-500">upper bound, not throughput</div></div>
            </div>
          )}
          {r?.warnings.length ? <Note tone="warn">{r.warnings.join("; ")}</Note> : null}
          {r && <Note>Model: {r.model_info.name} — validity: {r.model_info.valid}. Median prediction; real loss varies with terrain, clutter, antenna pattern and fading.</Note>}
          <Card title="Path loss vs distance (all models)">
            {curve.result && <Plot height={330} data={Object.entries(curve.result.curves).map(([m, y]) => ({ x: curve.result!.d_km, y, mode: "lines", name: models?.[m]?.name ?? m, line: { color: COLORS[m], width: m === p.model ? 3 : 1.5 } }))}
              layout={{ xaxis: { type: "log", title: { text: "distance [km]" } }, yaxis: { title: { text: "path loss [dB]" }, autorange: "reversed" }, shapes: [{ type: "line", x0: p.d_km, x1: p.d_km, yref: "paper", y0: 0, y1: 1, line: { color: "#fff", dash: "dot" } }] }} />}
            {curve.result && Object.entries(curve.result.warnings).filter(([, w]) => w.length).map(([m, w]) => <div key={m} className="text-xs text-amber-300">{m}: {w.join("; ")}</div>)}
          </Card>
        </div>
      </div>
      <Card title="Multipath propagation & fading">
        <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-6">
          <Field label="Power-delay profile"><select className="input" value={mp.profile} onChange={(e) => setMp({ ...mp, profile: e.target.value })}>{["itu_ped_a", "itu_veh_a", "flat"].map((m) => <option key={m}>{m}</option>)}</select></Field>
          <Field label="Speed km/h"><NumInput value={mp.speed_kmh} onChange={(v) => setMp({ ...mp, speed_kmh: v })} /></Field>
          <Field label="Rician K dB (blank=Rayleigh)"><input className="input" value={mp.k_factor_db ?? ""} onChange={(e) => setMp({ ...mp, k_factor_db: e.target.value === "" ? null : +e.target.value })} /></Field>
          <Field label="2-path delay µs"><NumInput step={0.1} value={mp.two_path_delay_us} onChange={(v) => setMp({ ...mp, two_path_delay_us: v })} /></Field>
          <Field label="2-path gain dB"><NumInput value={mp.two_path_gain_db} onChange={(v) => setMp({ ...mp, two_path_gain_db: v })} /></Field>
          <Field label="2-path phase °"><NumInput value={mp.two_path_phase_deg} onChange={(v) => setMp({ ...mp, two_path_phase_deg: v })} /></Field>
        </div>
        {fad.result && (
          <div className="grid gap-4 lg:grid-cols-3">
            <div><Plot height={260} data={[{ x: fad.result.time_s, y: fad.result.envelope_db, mode: "lines", line: { color: "#38bdf8", width: 1 } }]} layout={{ title: { text: `Fading envelope (f_D = ${fmt.num(fad.result.doppler_hz, 1)} Hz)`, font: { size: 12 } }, xaxis: { title: { text: "s" } }, yaxis: { title: { text: "dB rel. mean" } } }} />
              <div className="text-xs text-slate-400">1 % fade depth: {fmt.num(fad.result.envelope_stats.fade_margin_99pct_db, 1)} dB below median</div></div>
            <div><Plot height={260} data={[{ x: fad.result.frequency_response.freq_hz.map((f) => f / 1e6), y: fad.result.frequency_response.gain_db, mode: "lines", line: { color: "#a78bfa" } }]} layout={{ title: { text: "TDL frequency response", font: { size: 12 } }, xaxis: { title: { text: "MHz" } }, yaxis: { title: { text: "|H(f)| dB" } } }} />
              <div className="text-xs text-slate-400">RMS delay spread {fmt.num(fad.result.frequency_response.rms_delay_spread_ns, 0)} ns · B_c(50%) ≈ {fad.result.frequency_response.coherence_bw_hz_50pct ? fmt.hz(fad.result.frequency_response.coherence_bw_hz_50pct) : "∞"}</div></div>
            <div><Plot height={260} data={[{ x: fad.result.two_path.freq_hz.map((f) => f / 1e6), y: fad.result.two_path.gain_db, mode: "lines", line: { color: "#f59e0b" } }]} layout={{ title: { text: "Two-path (reflection) response", font: { size: 12 } }, xaxis: { title: { text: "MHz" } }, yaxis: { title: { text: "dB" } } }} />
              <div className="text-xs text-slate-400">Notch spacing 1/τ = {fad.result.two_path.notch_spacing_hz ? fmt.hz(fad.result.two_path.notch_spacing_hz) : "—"}</div></div>
          </div>
        )}
        <div className="mt-2 flex gap-2"><Pill>ITU-R M.1225 profiles</Pill><Pill>Clarke/Jakes sum-of-sinusoids</Pill><Pill tone="amber">SIMULATED</Pill></div>
      </Card>
      <Card title="Model reference"><KV rows={Object.entries(models ?? {}).map(([, v]) => [v.name, `${v.valid} · shadow σ ≈ ${v.sigma_db} dB`])} /></Card>
    </Page>
  );
}

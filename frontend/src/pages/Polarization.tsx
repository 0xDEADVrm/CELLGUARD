import { useEffect, useState } from "react";
import { Card, Field, KV, Note, Page, Plot } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAction } from "../lib/hooks";

interface PS { kind: string; angle_deg: number; hand: string; axial_ratio_db: number }
interface PR { plf_ideal: number; loss_db_ideal: number; plf_with_xpd: number; loss_db_with_xpd: number; tx_trace: { ex: number[]; ey: number[] }; rx_trace: { ex: number[]; ey: number[] }; tx_jones: number[][]; rx_jones: number[][]; sweep: { rx_angle_deg: number[]; plf_ideal: number[]; plf_with_xpd: number[] | null; loss_db_ideal: number[] }; formula: string; assumptions: string }

function StateEditor({ label, s, set }: { label: string; s: PS; set: (s: PS) => void }) {
  return (
    <Card title={label}>
      <div className="grid grid-cols-2 gap-2">
        <Field label="Type"><select className="input" value={s.kind} onChange={(e) => set({ ...s, kind: e.target.value })}>{["linear", "circular", "elliptical"].map((k) => <option key={k}>{k}</option>)}</select></Field>
        {s.kind !== "linear" && <Field label="Handedness"><select className="input" value={s.hand} onChange={(e) => set({ ...s, hand: e.target.value })}><option>RHCP</option><option>LHCP</option></select></Field>}
        {s.kind !== "circular" && <Field label={`${s.kind === "linear" ? "Orientation" : "Tilt"} ${s.angle_deg}° (0°=H, 90°=V)`}><input type="range" min={0} max={180} value={s.angle_deg} onChange={(e) => set({ ...s, angle_deg: +e.target.value })} className="w-full" /></Field>}
        {s.kind === "elliptical" && <Field label={`Axial ratio ${s.axial_ratio_db} dB`}><input type="range" min={0} max={30} value={s.axial_ratio_db} onChange={(e) => set({ ...s, axial_ratio_db: +e.target.value })} className="w-full" /></Field>}
      </div>
    </Card>
  );
}

export default function Polarization() {
  const [tx, setTx] = useState<PS>({ kind: "linear", angle_deg: 90, hand: "RHCP", axial_ratio_db: 3 });
  const [rx, setRx] = useState<PS>({ kind: "linear", angle_deg: 45, hand: "RHCP", axial_ratio_db: 3 });
  const [xpd, setXpd] = useState<number | null>(20);
  const q = useAction((b: object) => api.post<PR>("/api/rf/polarization", b));
  useEffect(() => { const t = setTimeout(() => q.run({ tx, rx, xpd_db: xpd }), 150); return () => clearTimeout(t); }, [JSON.stringify([tx, rx, xpd])]); // eslint-disable-line react-hooks/exhaustive-deps
  const r = q.result;
  const presets: [string, PS, PS][] = [
    ["V → V (aligned)", { ...tx, kind: "linear", angle_deg: 90 }, { ...rx, kind: "linear", angle_deg: 90 }],
    ["V → H (cross-pol)", { ...tx, kind: "linear", angle_deg: 90 }, { ...rx, kind: "linear", angle_deg: 0 }],
    ["Slant ±45°", { ...tx, kind: "linear", angle_deg: 45 }, { ...rx, kind: "linear", angle_deg: 135 }],
    ["RHCP → linear", { ...tx, kind: "circular", hand: "RHCP" }, { ...rx, kind: "linear", angle_deg: 30 }],
    ["RHCP → LHCP", { ...tx, kind: "circular", hand: "RHCP" }, { ...rx, kind: "circular", hand: "LHCP" }],
  ];
  return (
    <Page title="Polarization Analysis" subtitle="Jones-vector model of wave and antenna polarization; polarization loss factor (PLF) and antenna-orientation effects.">
      <div className="flex flex-wrap gap-2">{presets.map(([n, a, b]) => <button key={n} className="btn-ghost" onClick={() => { setTx(a); setRx(b); }}>{n}</button>)}</div>
      <div className="grid gap-4 lg:grid-cols-3">
        <StateEditor label="Incident wave (Tx antenna)" s={tx} set={setTx} />
        <StateEditor label="Receive antenna" s={rx} set={setRx} />
        <Card title="Depolarization">
          <Field label={xpd === null ? "XPD: ideal (∞)" : `Cross-polar discrimination XPD = ${xpd} dB`}><input type="range" min={0} max={40} value={xpd ?? 40} onChange={(e) => setXpd(+e.target.value)} className="w-full" /></Field>
          <button className="btn-ghost mt-2" onClick={() => setXpd(null)}>Ideal (no depolarization)</button>
          <p className="mt-2 text-xs text-slate-500">Multipath scattering couples power into the orthogonal polarization; typical urban XPD is 5–15 dB.</p>
        </Card>
      </div>
      {r && (
        <div className="grid gap-4 lg:grid-cols-[1fr_1fr_320px]">
          <Card title="E-field trajectories (one period)">
            <Plot height={320} data={[{ x: r.tx_trace.ex, y: r.tx_trace.ey, mode: "lines", name: "wave", line: { color: "#38bdf8", width: 3 } }, { x: r.rx_trace.ex, y: r.rx_trace.ey, mode: "lines", name: "antenna", line: { color: "#f59e0b", width: 2, dash: "dash" } }]}
              layout={{ xaxis: { range: [-1.1, 1.1], title: { text: "Ex (H)" }, scaleanchor: "y" }, yaxis: { range: [-1.1, 1.1], title: { text: "Ey (V)" } } }} />
          </Card>
          <Card title="PLF vs receive-antenna rotation (linear)">
            <Plot height={320} data={[{ x: r.sweep.rx_angle_deg, y: r.sweep.loss_db_ideal.map((v) => Math.min(v, 40)), mode: "lines", name: "ideal cos²θ", line: { color: "#38bdf8" } },
              ...(r.sweep.plf_with_xpd ? [{ x: r.sweep.rx_angle_deg, y: r.sweep.plf_with_xpd.map((v) => -10 * Math.log10(Math.max(v, 1e-4))), mode: "lines", name: `with XPD ${xpd} dB`, line: { color: "#f43f5e", dash: "dot" } }] : [])]}
              layout={{ xaxis: { title: { text: "Rx orientation [°]" } }, yaxis: { title: { text: "polarization loss [dB]" }, autorange: "reversed", range: [41, 0] } }} />
          </Card>
          <Card title="Result">
            <KV rows={[["PLF (ideal)", fmt.num(r.plf_ideal, 4)], ["Loss (ideal)", `${r.loss_db_ideal > 100 ? "∞" : fmt.num(r.loss_db_ideal, 2)} dB`], ["PLF (with XPD)", fmt.num(r.plf_with_xpd, 4)], ["Loss (with XPD)", `${fmt.num(r.loss_db_with_xpd, 2)} dB`],
              ["Tx Jones", r.tx_jones.map(([a, b]) => `${a.toFixed(3)}${b >= 0 ? "+" : ""}${b.toFixed(3)}j`).join(", ")], ["Rx Jones", r.rx_jones.map(([a, b]) => `${a.toFixed(3)}${b >= 0 ? "+" : ""}${b.toFixed(3)}j`).join(", ")]]} />
            <div className="mt-3 space-y-2"><Note>{r.formula}. Circular→linear = 0.5 (3 dB); RHCP→LHCP = 0 (ideal).</Note><Note tone="warn">{r.assumptions}</Note></div>
          </Card>
        </div>
      )}
    </Page>
  );
}

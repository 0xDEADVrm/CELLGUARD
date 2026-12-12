import { useState, type FormEvent } from "react";
import { Card, ErrorBox, KV, Loading, Note, Page, Pill, Plot } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface Summary { n: number; median: number; mad: number; mean: number; p05: number; p95: number; min: number; max: number }
interface Baseline {
  id: number; scope: "plmn_rat" | "cell"; key: string; mcc: string; mnc: string; rat: string; cell_identity: number | null; samples: number;
  confidence: string; frozen: boolean; first_seen: string; last_seen: string; computed_at: string; reviewed_by: string | null; reviewed_at: string | null;
  notes: string; usable_by_rules: boolean; note: string;
  stats: { rsrp?: Summary | null; rsrq?: Summary | null; sinr?: Summary | null; rssi?: Summary | null; rsrp_by_hour_utc?: Record<string, { n: number; median: number }>;
    geography?: { located: number; lat_min?: number; lat_max?: number; lon_min?: number; lon_max?: number }; devices?: number; cells?: number; pcis?: number[]; tacs?: number[]; arfcns?: number[] };
}
interface List { note: string; min_samples_for_rules: number; items: Baseline[] }

const S = ({ s, unit }: { s?: Summary | null; unit: string }) => (s ? <span>{s.median} {unit} <span className="text-slate-500">(MAD {s.mad}, 5–95 %: {s.p05}…{s.p95}, n={s.n})</span></span> : <span className="text-slate-500">not reported</span>);

export default function NetworkBaselines() {
  const { can } = useAuth();
  const [scope, setScope] = useState("");
  const list = useApi<List>(`/api/field/baselines${scope ? `?scope=${scope}` : ""}`, [scope]);
  const [sel, setSel] = useState<Baseline | null>(null);
  const recompute = useAction(async () => { const r = await api.post<{ baselines: number; frozen_kept: number }>("/api/field/baselines/recompute"); list.reload(); return r; });
  const review = useAction(async (b: Baseline, frozen: boolean, notes?: string) => { const r = await api.patch<Baseline>(`/api/field/baselines/${b.id}`, { frozen, notes }); setSel(r); list.reload(); });
  const del = useAction(async (b: Baseline) => { await api.del(`/api/field/baselines/${b.id}`); setSel(null); list.reload(); });
  const define = useAction(async (f: FormData) => {
    const b: Record<string, unknown> = Object.fromEntries([...f.entries()].filter(([, v]) => v !== ""));
    if (b.cell_identity) b.cell_identity = Number(b.cell_identity);
    const r = await api.post<Baseline>("/api/field/baselines", b);
    setSel(r);
    list.reload();
    return r;
  });
  const hours = sel?.stats.rsrp_by_hour_utc ? Object.entries(sel.stats.rsrp_by_hour_utc) : [];
  return (
    <Page title="Network Baselines" subtitle="What your own devices normally measure per network (MCC-MNC + RAT) and per serving cell. Rules compare new reports with these baselines; you review and freeze the ones you trust."
      actions={can("analyst") && <button className="btn" disabled={recompute.busy} onClick={() => recompute.run()}>{recompute.busy ? "Recomputing…" : "Recompute from field data"}</button>}>
      <Note>{list.data?.note ?? "Derived from your own field observations; not calibrated against the network operator."} A baseline is used by the RSRQ rule once it has at least {list.data?.min_samples_for_rules ?? 30} samples. Replayed recordings are excluded.</Note>
      {recompute.result && <Pill tone="green">{recompute.result.baselines} baselines updated, {recompute.result.frozen_kept} frozen kept</Pill>}
      <ErrorBox error={list.error ?? recompute.error} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Card title="Baselines" right={<select className="input w-40" value={scope} onChange={(e) => setScope(e.target.value)}><option value="">all scopes</option><option value="plmn_rat">network + RAT</option><option value="cell">cell</option></select>}>
          {list.loading && <Loading />}
          {list.data?.items.length ? <div className="max-h-[32rem] overflow-auto"><table className="tbl"><thead><tr><th>Scope</th><th>Key</th><th>Samples</th><th>RSRP median</th><th>RSRQ median</th><th>Confidence</th><th>Status</th></tr></thead>
            <tbody>{list.data.items.map((b) => <tr key={b.id} className={`cursor-pointer ${sel?.id === b.id ? "bg-sky-950/40" : ""}`} onClick={() => setSel(b)}>
              <td className="text-xs">{b.scope === "cell" ? "cell" : "network"}</td><td className="mono text-xs">{b.key}</td><td>{b.samples}</td>
              <td>{fmt.num(b.stats.rsrp?.median, 1)}</td><td>{fmt.num(b.stats.rsrq?.median, 1)}</td>
              <td><Pill tone={b.confidence === "high" ? "green" : b.confidence === "medium" ? "sky" : "slate"}>{b.confidence}</Pill></td>
              <td>{b.frozen ? <Pill tone="green">reviewed</Pill> : b.usable_by_rules ? <Pill tone="sky">auto</Pill> : <Pill>too few samples</Pill>}</td></tr>)}</tbody></table></div>
            : !list.loading && <p className="text-sm text-slate-500">No baselines yet. They are built from your phones' serving-cell reports: collect some field data in Live Monitor, then press “Recompute from field data”.</p>}
        </Card>
        <div className="space-y-4">
          {sel ? <Card title={sel.key} right={<Pill tone={sel.frozen ? "green" : "slate"}>{sel.frozen ? `reviewed by ${sel.reviewed_by}` : "not reviewed"}</Pill>}>
            <KV rows={[["Scope", sel.scope === "cell" ? `cell ${sel.cell_identity}` : `network ${sel.mcc}-${sel.mnc} on ${sel.rat}`], ["Samples", `${sel.samples} from ${sel.stats.devices ?? "?"} device(s)`],
              ["Period", `${fmt.utc(sel.first_seen)} → ${fmt.utc(sel.last_seen)}`], ["RSRP", <S key="1" s={sel.stats.rsrp} unit="dBm" />], ["RSRQ", <S key="2" s={sel.stats.rsrq} unit="dB" />],
              ["SINR", <S key="3" s={sel.stats.sinr} unit="dB" />], ["RSSI", <S key="4" s={sel.stats.rssi} unit="dBm" />],
              ["PCIs", (sel.stats.pcis ?? []).slice(0, 30).join(", ") || "—"], ...(sel.scope === "cell" ? [["TAC / ARFCN", `${(sel.stats.tacs ?? []).join(", ") || "—"} / ${(sel.stats.arfcns ?? []).join(", ") || "—"}`] as [string, string]] : [["Cells", sel.stats.cells ?? "—"] as [string, number | string]]),
              ["Area sampled", sel.stats.geography?.located ? `${sel.stats.geography.located} located reports, ${fmt.num(sel.stats.geography.lat_min, 4)}…${fmt.num(sel.stats.geography.lat_max, 4)}, ${fmt.num(sel.stats.geography.lon_min, 4)}…${fmt.num(sel.stats.geography.lon_max, 4)}` : "no located reports"],
              ["Computed", fmt.utc(sel.computed_at)], ["Notes", sel.notes || "—"]]} />
            {hours.length > 0 && <Plot height={200} data={[{ type: "scatter", mode: "lines+markers", x: hours.map(([h]) => Number(h)), y: hours.map(([, v]) => v.median), text: hours.map(([, v]) => `n=${v.n}`), hovertemplate: "%{x}h UTC: %{y} dBm (%{text})<extra></extra>", marker: { color: "#38bdf8", size: 7 } }]} layout={{ xaxis: { title: "hour of day (UTC)", range: [-0.5, 23.5], dtick: 3 }, yaxis: { title: "median RSRP dBm" }, margin: { t: 10, b: 40, l: 55, r: 10 } }} />}
            {can("analyst") && <div className="mt-3 flex flex-wrap gap-2">
              <button className="btn" onClick={() => review.run(sel, !sel.frozen)}>{sel.frozen ? "Unfreeze (recompute automatically)" : "Mark reviewed & freeze"}</button>
              {can("admin") && <button className="btn-ghost text-rose-300" onClick={() => del.run(sel)}>Delete baseline</button>}
            </div>}
            <ErrorBox error={review.error ?? del.error} />
            <p className="mt-2 text-xs text-slate-500">{sel.note} Freezing keeps these statistics fixed for the rules, e.g. after you checked that the samples come from normal conditions.</p>
          </Card> : <Card><p className="text-sm text-slate-400">Select a baseline to see its statistics, hour-of-day profile and review state.</p></Card>}
          {can("analyst") && <Card title="Define a baseline">
            <form className="grid grid-cols-2 gap-2" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); define.run(new FormData(e.currentTarget)); }}>
              <select className="input" name="scope" defaultValue="cell"><option value="cell">one cell</option><option value="plmn_rat">network + RAT</option></select>
              <select className="input" name="rat" defaultValue="4G">{["2G", "3G", "4G", "5G"].map((r) => <option key={r}>{r}</option>)}</select>
              <input className="input" name="mcc" placeholder="MCC (e.g. 404)" pattern="\d{3}" required />
              <input className="input" name="mnc" placeholder="MNC (e.g. 49)" pattern="\d{2,3}" required />
              <input className="input col-span-2" name="cell_identity" type="number" min={0} placeholder="cell identity (cell scope)" />
              <input className="input col-span-2" name="notes" placeholder="notes" />
              <button className="btn" disabled={define.busy}>Compute</button>
              <div className="col-span-2"><ErrorBox error={define.error} /></div>
            </form>
          </Card>}
        </div>
      </div>
    </Page>
  );
}

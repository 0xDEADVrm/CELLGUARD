import { useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { Card, DataStatus, ErrorBox, Note, Page, Pill, Plot, Severity, Stat } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAction, usePolling } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface Device {
  id: number; name: string; kind: "phone" | "sdr"; token_hint: string; authorization_ref: string; owner: string;
  latitude: number | null; longitude: number | null; is_active: boolean; created_at: string; last_seen_at: string | null;
  last_ip: string | null; records_received: number; online: boolean; notes: string;
}
interface Obs {
  id: number; device: string; observed_at: string; rat: string; mcc: string | null; mnc: string | null; lac_tac: number | null;
  cell_identity: number | null; pci: number | null; arfcn: number | null; registered: boolean; rsrp: number | null; rsrq: number | null;
  sinr: number | null; rssi: number | null; probe_lat: number | null; probe_lon: number | null; match_source: string | null; matched_cell_id: number | null; reference_available: boolean | null;
  received_at?: string | null; measurement_source?: string | null; location_source?: string | null; location_age_s?: number | null; seq?: number | null;
  validation_status?: string | null; validation_warnings?: string[] | null; ingest_latency_ms?: number | null; transition?: string | null;
}
interface PipeDev { device_id: number; device: string; accepted: number; duplicates: number; rejected: number; ingest_success_rate: number | null; seq_gaps: number;
  latency_ms: { p50: number | null; p95: number | null }; queue_depth: number | null; clock_offset_s: number | null; agent_version: string | null; last_heartbeat_at: string | null;
  diagnostics: { location?: { fix: boolean; provider: string | null }; cellinfo?: { cells: number }; battery?: { percentage?: number }; storage_full?: boolean; last_error?: string | null } | null }
interface Pipe { window_hours: number; devices: PipeDev[]; totals: { accepted: number; rejected: number; duplicates: number; seq_gaps: number; ingest_success_rate: number | null } }
interface Sweep { id: number; device: string; observed_at: string; f_start_hz: number; bin_hz: number; power_db: number[]; noise_floor_db: number; occupancy: number; peak_hz: number; peak_db: number; units: string }
interface Alert { id: number; severity: string; title: string; category: string; created_at: string; data_status: string; detector: string; status: string }
interface Status {
  now_utc: string; scope: string; devices: Device[]; online: number; opencellid_configured: boolean; plmns_without_reference: string[];
  counts: { observations_24h: number; observations_total: number; sweeps_24h: number; sweeps_total: number; alerts_24h: number; observed_cells: number; reference_cells: number };
  observations: Obs[]; latest_sweeps: Sweep[]; noise_floor_history: Record<string, { t: string; noise_floor_db: number; occupancy: number }[]>; alerts: Alert[];
}

export default function LiveMonitor() {
  const { can } = useAuth();
  const isAdmin = can("admin");
  const { data: st, error } = usePolling<Status>("/api/live/status", 3000);
  const { data: pipe } = usePolling<Pipe>("/api/live/pipeline?hours=24", 15000);
  const [created, setCreated] = useState<(Device & { token: string }) | null>(null);
  const [kind, setKind] = useState<"phone" | "sdr">("phone");
  const reg = useAction(async (f: FormData) => {
    const b: Record<string, unknown> = Object.fromEntries([...f.entries()].filter(([, v]) => v !== ""));
    for (const k of ["latitude", "longitude"]) if (b[k] !== undefined) b[k] = Number(b[k]);
    const r = await api.post<Device & { token: string }>("/api/live/devices", b);
    setCreated(r);
    return r;
  });
  const patch = useAction(async (id: number, b: object) => {
    const r = await api.patch<Device & { token?: string }>(`/api/live/devices/${id}`, b);
    if (r.token) setCreated(r as Device & { token: string });
  });
  const ocid = useAction(async (f: FormData) => api.post<{ imported: number; rejected: number; api: { received: number }; attribution: string }>(
    "/api/live/opencellid/fetch", Object.fromEntries([...f.entries()].map(([k, v]) => [k, Number(v)]))));
  const server = typeof window !== "undefined" ? window.location.origin : "https://your-cellguard";
  const sweepPlots = useMemo(() => (st?.latest_sweeps ?? []).map((s) => ({
    x: s.power_db.map((_, i) => (s.f_start_hz + i * s.bin_hz) / 1e6), y: s.power_db, type: "scatter", mode: "lines", name: s.device, line: { width: 1 },
  })), [st?.latest_sweeps]);
  const floorPlots = useMemo(() => Object.entries(st?.noise_floor_history ?? {}).map(([n, h]) => ({
    x: h.map((p) => p.t), y: h.map((p) => p.noise_floor_db), type: "scatter", mode: "lines+markers", name: n, marker: { size: 3 },
  })), [st?.noise_floor_history]);
  const c = st?.counts;
  return (
    <Page title="Live Monitor" subtitle="Real-time, receive-only data from your registered sensors: phones report their own modem cell information, SDR receivers report power sweeps. Refreshes every 3 s.">
      <ErrorBox error={error} />
      <Note>{st?.scope ?? "Receive-only."} Use only devices you own or are authorized to operate, where receiving is lawful. Rules raise <b>observations</b> for analyst review, never verdicts.</Note>
      <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Sensors online" value={st ? `${st.online} / ${st.devices.length}` : "—"} tone={st?.online ? "good" : "default"} hint="seen within 90 s" />
        <Stat label="Cell reports (24 h)" value={c?.observations_24h ?? "—"} hint={`${c?.observations_total ?? 0} total`} />
        <Stat label="Sweeps (24 h)" value={c?.sweeps_24h ?? "—"} hint={`${c?.sweeps_total ?? 0} total`} />
        <Stat label="Live alerts (24 h)" value={c?.alerts_24h ?? "—"} tone={c?.alerts_24h ? "warn" : "default"} />
        <Stat label="Cells seen live" value={c?.observed_cells ?? "—"} />
        <Stat label="Reference cells" value={c?.reference_cells ?? "—"} hint={st && !st.counts.reference_cells ? "import / fetch to enable unknown-cell rule" : undefined} />
      </div>
      {st && !st.devices.length && <Note tone="warn">No sensors registered yet, so there is no live data. {isAdmin ? "Register a phone or SDR sensor below, then run the agent on it (tools/agent)." : "Ask an administrator to register a sensor."}</Note>}

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card title="Sensors">
          <div className="overflow-x-auto"><table className="tbl"><thead><tr><th /><th>Name</th><th>Kind</th><th>Last seen (UTC)</th><th>Records</th><th>Authorization</th></tr></thead>
            <tbody>{st?.devices.map((d) => (
              <tr key={d.id}>
                <td><span className={`inline-block h-2.5 w-2.5 rounded-full ${d.online ? "bg-emerald-400" : d.is_active ? "bg-slate-600" : "bg-rose-700"}`} title={d.online ? "online" : d.is_active ? "offline" : "disabled"} /></td>
                <td className="whitespace-nowrap">{d.name}<div className="mono text-[10px] text-slate-500">{d.token_hint}…</div>
                  {isAdmin && <div className="mt-0.5 flex gap-2 text-[11px]"><button className="text-sky-300 hover:underline" onClick={() => patch.run(d.id, { is_active: !d.is_active })}>{d.is_active ? "disable" : "enable"}</button>
                    <button className="text-sky-300 hover:underline" onClick={() => patch.run(d.id, { rotate_token: true })}>new token</button></div>}</td>
                <td><Pill tone={d.kind === "sdr" ? "amber" : "sky"}>{d.kind}</Pill>{d.latitude !== null && <div className="text-[10px] text-slate-500">{d.latitude.toFixed(5)}, {d.longitude?.toFixed(5)}</div>}</td>
                <td className="whitespace-nowrap text-xs">{fmt.utc(d.last_seen_at)}</td>
                <td>{d.records_received}</td>
                <td className="text-xs">{d.authorization_ref}</td>
              </tr>))}</tbody></table></div>
          <ErrorBox error={patch.error} />
          {isAdmin && (
            <form className="mt-3 grid grid-cols-2 gap-2 md:grid-cols-3" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); reg.run(new FormData(e.currentTarget)); }}>
              <input className="input" name="name" placeholder="name (e.g. phone-anil)" required maxLength={64} pattern="[A-Za-z0-9_. \-]+" title="letters, digits, space, dot, underscore and hyphen" />
              <select className="input" name="kind" value={kind} onChange={(e) => setKind(e.target.value as "phone" | "sdr")}><option value="phone">phone (cell info)</option><option value="sdr">sdr (spectrum)</option></select>
              <input className="input" name="authorization_ref" placeholder="authorization ref (e.g. own device)" required />
              {kind === "sdr" && <><input className="input" name="latitude" type="number" step="any" placeholder="surveyed latitude" required /><input className="input" name="longitude" type="number" step="any" placeholder="surveyed longitude" required /></>}
              <input className="input md:col-span-1" name="notes" placeholder="notes" />
              <button className="btn" disabled={reg.busy}>Register sensor</button>
              <div className="col-span-2 md:col-span-3"><ErrorBox error={reg.error} /></div>
            </form>)}
          {created && (
            <div className="mt-3 rounded-lg border border-amber-700 bg-amber-950/40 p-3 text-sm">
              <div className="font-semibold text-amber-200">Device token for “{created.name}” — shown once, copy it now</div>
              <div className="mono mt-1 break-all text-xs text-amber-100">{created.token}</div>
              <div className="mt-2 text-xs text-slate-300">On the device ({created.kind === "phone" ? "Android + Termux + Termux:API" : "PC with an RTL-SDR"}):</div>
              <pre className="mt-1 overflow-x-auto rounded bg-slate-950 p-2 text-[11px] text-slate-300">{`echo '${created.token}' > ~/.cellguard_token && chmod 600 ~/.cellguard_token
python3 cellguard_agent.py --server ${server} --token-file ~/.cellguard_token doctor
python3 cellguard_agent.py --server ${server} --token-file ~/.cellguard_token ${created.kind === "phone" ? "phone --interval 15 --location gps" : "rtl-power -f 925M:960M:10k -i 10 -g 30"}`}</pre>
              <div className="mt-1 text-[11px] text-slate-400">The agent keeps every capture in a local queue (~/.cellguard/queue.db) until the server acknowledges it, so Wi-Fi drops or a stopped laptop lose nothing. Add --allow-http only for a plain-HTTP trial on your own network.</div>
              <button className="btn-ghost mt-1 text-xs" onClick={() => setCreated(null)}>I have stored it — hide</button>
            </div>)}
        </Card>

        <Card title="Live alerts" right={<Link className="text-xs text-sky-300" to="/alerts">Alert Center →</Link>}>
          {st?.alerts.length ? <table className="tbl"><thead><tr><th>#</th><th>Severity</th><th>Observation</th><th>Data</th><th>UTC</th></tr></thead>
            <tbody>{st.alerts.map((a) => <tr key={a.id}><td>{a.id}</td><td><Severity s={a.severity} /></td><td className="text-xs">{a.title}<div className="text-slate-500">{a.detector} · {a.status}</div></td><td><DataStatus s={a.data_status} /></td><td className="whitespace-nowrap text-xs">{fmt.utc(a.created_at)}</td></tr>)}</tbody></table>
            : <p className="text-sm text-slate-500">No live alerts.</p>}
        </Card>
      </div>

      {!!pipe?.devices.length && <Card title="Delivery pipeline (24 h)" className="mt-4" right={<Link className="text-xs text-sky-300" to="/field">Field Validation →</Link>}>
        <div className="overflow-x-auto"><table className="tbl"><thead><tr><th>Sensor</th><th>Accepted</th><th>Duplicates</th><th>Rejected</th><th>Success</th><th>Seq gaps</th><th>Latency p50 / p95</th><th>Agent queue</th><th>Clock offset</th><th>GPS / cell API</th><th>Agent</th></tr></thead>
          <tbody>{pipe.devices.map((d) => <tr key={d.device_id}>
            <td className="text-xs">{d.device}</td><td>{d.accepted}</td><td>{d.duplicates}</td><td className={d.rejected ? "text-amber-300" : ""}>{d.rejected}</td>
            <td>{d.ingest_success_rate == null ? "—" : `${(d.ingest_success_rate * 100).toFixed(1)} %`}</td><td className={d.seq_gaps ? "text-amber-300" : ""}>{d.seq_gaps}</td>
            <td className="text-xs">{d.latency_ms.p50 == null ? "—" : `${Math.round(d.latency_ms.p50)} / ${Math.round(d.latency_ms.p95 ?? 0)} ms`}</td>
            <td>{d.queue_depth ?? "—"}{d.diagnostics?.storage_full && <Pill tone="red">storage full</Pill>}</td>
            <td className={Math.abs(d.clock_offset_s ?? 0) > 30 ? "text-amber-300" : ""}>{d.clock_offset_s == null ? "—" : `${d.clock_offset_s.toFixed(1)} s`}</td>
            <td className="text-xs">{d.diagnostics ? <>{d.diagnostics.location?.fix ? <Pill tone="green">{d.diagnostics.location.provider ?? "fix"}</Pill> : <Pill tone="amber">no fix</Pill>} {d.diagnostics.cellinfo ? <Pill tone={d.diagnostics.cellinfo.cells ? "green" : "amber"}>{d.diagnostics.cellinfo.cells} cells</Pill> : null}</> : <span className="text-slate-500">no heartbeat (agent &lt; 2.4)</span>}</td>
            <td className="mono text-[10px]">{d.agent_version ?? "—"}{d.diagnostics?.last_error && <div className="text-rose-300" title={d.diagnostics.last_error}>last error</div>}</td></tr>)}</tbody></table></div>
        <p className="mt-2 text-xs text-slate-500">Latency = device observation time → server receipt, so it includes time spent in the agent's offline queue. Duplicates are re-sent records the server already had (acknowledged, not stored twice). Rejected records are kept with their reason under Field Validation.</p>
      </Card>}

      <Card title="Cell reports from phones (latest 50)" className="mt-4">
        {!!st?.plmns_without_reference?.length && <div className="mb-3"><Note tone="warn">
          Your phones are on network{st.plmns_without_reference.length > 1 ? "s" : ""} <b className="mono">{st.plmns_without_reference.join(", ")}</b>, which
          {st.plmns_without_reference.length > 1 ? " have" : " has"} no reference towers loaded, so the unknown-cell check is off for
          {st.plmns_without_reference.length > 1 ? " them" : " it"}. Fetch an OpenCelliD area around you (below), or import a CSV under
          Settings &amp; Admin → Data sources.</Note></div>}
        {st?.observations.length ? <div className="max-h-96 overflow-auto"><table className="tbl"><thead><tr><th>UTC</th><th>Device</th><th>RAT</th><th>PLMN</th><th>TAC/LAC</th><th>Cell ID</th><th>PCI</th><th>ARFCN</th><th>RSRP</th><th>RSRQ</th><th>SINR</th><th>RSSI</th><th>Match</th><th>Provenance</th></tr></thead>
          <tbody>{st.observations.map((o) => <tr key={o.id} className={o.registered ? "" : "text-slate-500"}>
            <td className="whitespace-nowrap text-xs">{fmt.utc(o.observed_at)}</td><td className="text-xs">{o.device}</td><td>{o.rat}{o.registered && <span className="ml-1 text-[10px] text-emerald-300">serving</span>}</td>
            <td className="mono text-xs">{o.mcc ? `${o.mcc}-${o.mnc}` : "—"}</td><td>{o.lac_tac ?? "—"}</td><td className="mono text-xs">{o.cell_identity ?? "—"}</td><td>{o.pci ?? "—"}</td><td>{o.arfcn ?? "—"}</td>
            <td>{fmt.num(o.rsrp, 0)}</td><td>{fmt.num(o.rsrq, 1)}</td><td>{fmt.num(o.sinr, 1)}</td><td>{fmt.num(o.rssi, 0)}</td>
            <td>{o.match_source === "reference" ? <Pill tone="green">reference</Pill> : o.match_source === "observed" ? (o.reference_available === false ? <Pill>no reference list</Pill> : <Pill tone="amber">not in reference</Pill>) : <span className="text-xs">—</span>}
              {o.matched_cell_id && <Link className="ml-1 text-[10px] text-sky-300" to={`/cell/${o.matched_cell_id}`}>cell</Link>}</td>
            <td className="whitespace-nowrap text-[10px]">{o.measurement_source === "replay" ? <Pill tone="amber">REPLAY</Pill> : o.measurement_source ? <Pill tone="sky">live</Pill> : <span className="text-slate-500">v1</span>}
              {o.location_source && <span className="ml-1">{o.location_source}{o.location_age_s != null && o.location_age_s > 60 ? ` (${Math.round(o.location_age_s)} s old)` : ""}</span>}
              {o.transition && <span className="ml-1 text-amber-300">{o.transition}</span>}
              {!!o.validation_warnings?.length && <span className="ml-1 text-amber-300" title={o.validation_warnings.join("; ")}>⚠ {o.validation_warnings.length}</span>}
              {o.seq != null && <span className="ml-1 text-slate-500">#{o.seq}</span>}</td></tr>)}</tbody></table></div>
          : <p className="text-sm text-slate-500">No cell reports yet.</p>}
        <p className="mt-2 text-xs text-slate-500">Handset values are the modem's own reports (RSRP accuracy per 3GPP TS 36.133 for LTE and TS 38.133 for NR, roughly ±6 dB absolute). Neighbour cells usually report only a PCI; Cell ID "—" means the modem did not decode it. Serving-cell values of matched cells also appear in Signal Analytics as VERIFIED_SOURCE measurements; cells first seen live are placed at the device position (ESTIMATED, ±5 km), then from the 3rd located report at the signal-weighted centroid of the reports, with a computed precision. A phone that stays in one place can only place a tower at its own position: move around to improve the estimate.</p>
      </Card>

      <div className="mt-4 grid gap-4 xl:grid-cols-2">
        <Card title="Latest spectrum sweep per SDR sensor">
          {sweepPlots.length ? <Plot data={sweepPlots} layout={{ xaxis: { title: "MHz" }, yaxis: { title: "dB (uncalibrated)" } }} />
            : <p className="text-sm text-slate-500">No sweeps yet.</p>}
          {st?.latest_sweeps.map((s) => <div key={s.id} className="text-xs text-slate-400">{s.device}: floor {fmt.num(s.noise_floor_db, 1)} dB · occupancy {(s.occupancy * 100).toFixed(1)} % · peak {fmt.hz(s.peak_hz)} at {fmt.num(s.peak_db, 1)} dB · {fmt.utc(s.observed_at)}</div>)}
        </Card>
        <Card title="Noise floor history">
          {floorPlots.length ? <Plot data={floorPlots} layout={{ yaxis: { title: "noise floor, dB (rel.)" } }} /> : <p className="text-sm text-slate-500">No history yet.</p>}
          <p className="mt-2 text-xs text-slate-500">Noise floor = 20th percentile of bins; a sub-band rise &gt; max(10 dB, 5σ) over the sensor's own baseline (≥10 sweeps) raises a FREQUENCY_ANOMALY observation. When ≥3 fixed sensors see the same rise, an RSS position estimate (ESTIMATED, with 95 % ellipse) is raised for the transmitter.</p>
        </Card>
      </div>

      {isAdmin && (
        <Card title="Reference towers from OpenCelliD (public API)" className="mt-4" right={st && (st.opencellid_configured ? <Pill tone="green">API key configured</Pill> : <Pill tone="amber">set CELLGUARD_OPENCELLID_KEY</Pill>)}>
          <form className="flex flex-wrap items-end gap-2" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); ocid.run(new FormData(e.currentTarget)); }}>
            {["lat_min", "lon_min", "lat_max", "lon_max"].map((k) => <label key={k} className="block"><span className="label">{k}</span><input className="input w-32" name={k} type="number" step="any" required /></label>)}
            <button className="btn" disabled={ocid.busy || !st?.opencellid_configured}>{ocid.busy ? "Fetching…" : "Fetch area"}</button>
          </form>
          {ocid.result && <div className="mt-2"><Pill tone="green">imported {ocid.result.imported}, rejected {ocid.result.rejected} of {ocid.result.api.received}</Pill> <span className="text-xs text-slate-400">{ocid.result.attribution}</span></div>}
          <ErrorBox error={ocid.error} />
          {st && !st.opencellid_configured && <div className="mt-2"><Note tone="warn">No OpenCelliD key is loaded. Add the line{" "}
            <span className="mono">CELLGUARD_OPENCELLID_KEY=pk.…</span> to <span className="mono">backend/.env</span> (not the project-root .env,
            which is for Docker), then stop and restart the engine (uvicorn). Docker: set it in the root .env and run docker compose up -d.</Note></div>}
          <p className="mt-2 text-xs text-slate-500">Areas up to 4 km² per request (e.g. 2 km × 2 km); split larger areas. Crowdsourced positions are labelled ESTIMATED with the reported range as precision. A loaded reference list enables the unknown-cell rule for that PLMN. Offline CSV files (cut to your area with tools/filter_opencellid.py) can be imported under Settings &amp; Admin → Data sources.</p>
        </Card>)}
    </Page>
  );
}

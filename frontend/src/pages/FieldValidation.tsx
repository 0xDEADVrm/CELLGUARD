import { useState, type FormEvent } from "react";
import { Card, ErrorBox, JsonView, KV, Loading, Note, Page, Pill, Plot, Stat } from "../components/ui";
import { api, download, fmt } from "../lib/api";
import { useAction, useApi, usePolling } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface Lat { p50: number | null; p95: number | null; max: number | null; n: number; note: string }
interface DevPipe {
  device_id: number; device: string; kind: string; batches: number; records_received: number; accepted: number; duplicates: number;
  rejected: number; ingest_success_rate: number | null; seq_gaps: number; latency_ms: Lat; processing_ms_p95: number | null;
  replayed_records: number; reject_reasons: Record<string, number>;
  gaps: { interval_s: number | null; gap_count: number; longest_gap_s: number | null; gaps: { from: string; to: string; seconds: number }[] };
  heartbeats: number; last_heartbeat_at: string | null; queue_depth: number | null; clock_offset_s: number | null; agent_version: string | null;
  uptime_s: number | null; connectivity_interruptions_reported: number; last_seen_at: string | null;
  diagnostics: { interval_s?: number; battery?: { percentage?: number; plugged?: string }; cellinfo?: { cells: number; serving: number; with_rsrp: number };
    location?: { fix: boolean; provider: string | null; accuracy_m: number | null }; storage_full?: boolean; last_error?: string | null; offline_since?: string | null };
}
interface Pipeline { window_hours: number; devices: DevPipe[]; totals: { accepted: number; rejected: number; duplicates: number; seq_gaps: number; ingest_success_rate: number | null } }
interface Device { id: number; name: string; kind: string; online: boolean }
interface Sess { id: number; name: string; device: string; device_id: number; mode: string; test_area: string; authorization_ref: string; started_at: string; ended_at: string | null; running: boolean; observations: number; case_id: number | null; evidence_id: number | null; created_by: string }
interface Robust { n: number; median: number; mad: number; min: number; max: number }
interface MoveSeg { reports: number; rsrp_dbm: Robust | null; rsrq_db: Robust | null; serving_cell_changes: number; distinct_cells: number }
interface Report {
  validation_kind: string; validation_note?: string; session: { name: string; device: string; mode_declared: string; started_at: string; ended_at: string | null; duration_s: number };
  records: { total: number; live: number; replayed: number; serving: number; neighbour: number };
  collection: { captures: number; interval_s: number | null; expected_captures: number | null; capture_completeness: number | null; cellular_api_availability: number | null; cellinfo_ok_in_heartbeats: number | null };
  gps: { availability: number | null; by_source: Record<string, number>; accuracy_m: Robust | null; stale_fixes: number };
  missing_pct_serving: Record<string, number>; missing_note: string; validation: { with_warnings: number };
  delivery: { batches: number; accepted: number; duplicates: number; rejected: number; ingest_success_rate: number | null; seq_gaps: number; latency_ms: Lat; reject_reasons: Record<string, number> };
  gaps: { gap_count: number; longest_gap_s: number | null; threshold_s?: number; gaps: { from: string; to: string; seconds: number }[] };
  agent: { heartbeats: number; uptime_s_max: number | null; queue_depth_max: number | null; queue_depth_last: number | null; connectivity_interruptions: number; clock_offset_s_last: number | null; battery_last: { percentage?: number } | null; agent_version: string | null };
  network: { distinct_serving_cells: number; rats: Record<string, number>; transitions: number; rsrp_dbm: Robust | null };
  movement: { located_points_used: number; distance_m: number; stationary: MoveSeg; moving: MoveSeg; note: string };
  alerts: { total: number; by_rule: Record<string, number>; dispositions: Record<string, number> }; limitations: string[];
}
interface Case { id: number; case_number: string; title: string; status: string }
interface Verify { valid: boolean; session: string; manifest_sha256: string; checks: { check: string; ok: boolean; detail?: string }[]; statement: string }

const pct = (v: number | null | undefined) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(1)} %`);
const dur = (s: number | null | undefined) => (s === null || s === undefined ? "—" : s < 120 ? `${s.toFixed(0)} s` : s < 7200 ? `${(s / 60).toFixed(0)} min` : `${(s / 3600).toFixed(1)} h`);

function SensorHealth({ p }: { p: DevPipe }) {
  const d = p.diagnostics ?? {};
  const hbAge = p.last_heartbeat_at ? (Date.now() - new Date(p.last_heartbeat_at).getTime()) / 1000 : null;
  return (
    <tr>
      <td className="whitespace-nowrap">{p.device}<div className="text-[10px] text-slate-500">{p.kind} · agent {p.agent_version ?? "pre-2.4 / none"}</div></td>
      <td className="whitespace-nowrap text-xs">{fmt.utc(p.last_seen_at)}<div className="text-slate-500">heartbeat {hbAge === null ? "never" : `${dur(hbAge)} ago`}</div></td>
      <td>{p.accepted}<div className="text-[10px] text-slate-500">{p.batches} batches</div></td>
      <td>{pct(p.ingest_success_rate)}</td>
      <td>{p.duplicates}</td>
      <td className={p.rejected ? "text-amber-300" : ""}>{p.rejected}</td>
      <td className={p.seq_gaps ? "text-amber-300" : ""}>{p.seq_gaps}</td>
      <td className="text-xs">{p.latency_ms.n ? `${fmt.num((p.latency_ms.p50 ?? 0) / 1000, 1)} / ${fmt.num((p.latency_ms.p95 ?? 0) / 1000, 1)} s` : "—"}</td>
      <td className="text-xs">{p.gaps.gap_count}{p.gaps.longest_gap_s !== null && <div className="text-slate-500">longest {dur(p.gaps.longest_gap_s)}</div>}</td>
      <td className={p.queue_depth ? "text-amber-300" : ""}>{p.queue_depth ?? "—"}{d.storage_full && <div><Pill tone="red">queue full</Pill></div>}</td>
      <td className={p.clock_offset_s !== null && Math.abs(p.clock_offset_s) > 30 ? "text-rose-300" : ""}>{p.clock_offset_s === null ? "—" : `${p.clock_offset_s.toFixed(1)} s`}</td>
      <td className="whitespace-nowrap text-xs">{d.cellinfo ? `${d.cellinfo.serving} serving / ${d.cellinfo.cells} cells` : "—"}<div className="text-slate-500">{d.location ? (d.location.fix ? `${d.location.provider} ±${d.location.accuracy_m ?? "?"} m` : "no location fix") : ""}</div></td>
      <td className="text-xs">{d.battery?.percentage !== undefined ? `${d.battery.percentage} % ${d.battery.plugged === "UNPLUGGED" ? "" : "⚡"}` : "—"}<div className="text-slate-500">up {dur(p.uptime_s)}</div></td>
      <td className="max-w-48 text-[11px] text-amber-200">{d.offline_since ? `offline since ${fmt.utc(d.offline_since)}. ` : ""}{d.last_error ?? ""}{p.connectivity_interruptions_reported ? ` (${p.connectivity_interruptions_reported} interruptions)` : ""}</td>
    </tr>
  );
}

function ReportView({ r }: { r: Report }) {
  const mv = r.movement;
  const missing = Object.entries(r.missing_pct_serving);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Pill tone={r.validation_kind === "live device measurements" ? "green" : "amber"}>{r.validation_kind}</Pill>{r.validation_note && <span className="ml-2 text-[11px] text-slate-500">{r.validation_note}</span>}
        <span className="text-xs text-slate-400">{r.session.device} · declared {r.session.mode_declared} · {dur(r.session.duration_s)} · {fmt.utc(r.session.started_at)} → {r.session.ended_at ? fmt.utc(r.session.ended_at) : "running"}</span>
      </div>
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-6">
        <Stat label="Records" value={r.records.total} hint={`${r.records.serving} serving · ${r.records.neighbour} neighbour${r.records.replayed ? ` · ${r.records.replayed} replayed` : ""}`} />
        <Stat label="Capture completeness" value={pct(r.collection.capture_completeness)} hint={`${r.collection.captures} of ≈${r.collection.expected_captures ?? "?"} at ${r.collection.interval_s ?? "?"} s`} />
        <Stat label="Cellular API availability" value={pct(r.collection.cellular_api_availability)} hint="captures with a serving cell" />
        <Stat label="GPS availability" value={pct(r.gps.availability)} hint={r.gps.accuracy_m ? `median ±${r.gps.accuracy_m.median} m` : "no fixes"} />
        <Stat label="Ingest success" value={pct(r.delivery.ingest_success_rate)} hint={`${r.delivery.duplicates} dup · ${r.delivery.rejected} rejected · ${r.delivery.seq_gaps} missing seq`} tone={r.delivery.seq_gaps || r.delivery.rejected ? "warn" : "good"} />
        <Stat label="Data gaps" value={r.gaps.gap_count} hint={r.gaps.longest_gap_s !== null ? `longest ${dur(r.gaps.longest_gap_s)} (> ${r.gaps.threshold_s ?? "?"} s counts)` : undefined} tone={r.gaps.gap_count ? "warn" : "default"} />
      </div>
      <div className="grid gap-3 xl:grid-cols-2">
        <Card title="Missing serving-cell fields">
          {missing.length ? <Plot height={220} data={[{ type: "bar", x: missing.map(([k]) => k), y: missing.map(([, v]) => v), marker: { color: missing.map(([, v]) => (v >= 99 ? "#64748b" : v > 20 ? "#f59e0b" : "#10b981")) } }]} layout={{ yaxis: { title: "% missing", range: [0, 100] }, margin: { t: 10, b: 40, l: 50, r: 10 } }} /> : <p className="text-sm text-slate-500">No serving-cell records.</p>}
          <p className="text-xs text-slate-500">{r.missing_note}</p>
        </Card>
        <Card title="Stationary vs moving (from GPS speed)">
          <div className="overflow-x-auto"><table className="tbl"><thead><tr><th /><th>Reports</th><th>RSRP median</th><th>RSRP spread (MAD)</th><th>Cell changes</th><th>Cells</th></tr></thead>
            <tbody>{(["stationary", "moving"] as const).map((k) => <tr key={k}><td>{k}</td><td>{mv[k].reports}</td><td>{mv[k].rsrp_dbm ? `${mv[k].rsrp_dbm!.median} dBm` : "—"}</td><td>{mv[k].rsrp_dbm ? `${mv[k].rsrp_dbm!.mad} dB` : "—"}</td><td>{mv[k].serving_cell_changes}</td><td>{mv[k].distinct_cells}</td></tr>)}</tbody></table></div>
          <p className="mt-1 text-xs text-slate-500">{mv.located_points_used} GPS points (≤ 50 m accuracy) · {(mv.distance_m / 1000).toFixed(2)} km travelled. {mv.note}</p>
        </Card>
      </div>
      <div className="grid gap-3 2xl:grid-cols-3">
        <Card title="Delivery & agent"><KV rows={[
          ["Latency p50 / p95", r.delivery.latency_ms.n ? `${fmt.num((r.delivery.latency_ms.p50 ?? 0) / 1000, 1)} / ${fmt.num((r.delivery.latency_ms.p95 ?? 0) / 1000, 1)} s` : "—"],
          ["Batches", r.delivery.batches], ["Heartbeats", r.agent.heartbeats], ["Uptime (max)", dur(r.agent.uptime_s_max)],
          ["Queue depth max / last", `${r.agent.queue_depth_max ?? "—"} / ${r.agent.queue_depth_last ?? "—"}`],
          ["Connectivity interruptions", r.agent.connectivity_interruptions], ["Clock offset", r.agent.clock_offset_s_last === null ? "—" : `${r.agent.clock_offset_s_last.toFixed(1)} s`],
          ["Battery (last)", r.agent.battery_last?.percentage !== undefined ? `${r.agent.battery_last.percentage} %` : "—"]]} /></Card>
        <Card title="Network"><KV rows={[["Serving cells", r.network.distinct_serving_cells], ["RAT share", Object.entries(r.network.rats).map(([k, v]) => `${k}: ${v}`).join(" · ") || "—"],
          ["RAT / cell transitions", r.network.transitions], ["RSRP median (spread)", r.network.rsrp_dbm ? `${r.network.rsrp_dbm.median} dBm (MAD ${r.network.rsrp_dbm.mad} dB)` : "—"],
          ["GPS sources", Object.entries(r.gps.by_source).map(([k, v]) => `${k}: ${v}`).join(" · ") || "—"], ["Stale fixes (>2 min)", r.gps.stale_fixes],
          ["Records with warnings", r.validation.with_warnings]]} /></Card>
        <Card title="Observations raised"><KV rows={[["Total", r.alerts.total], ...Object.entries(r.alerts.by_rule).map(([k, v]) => [k.replace("live:", ""), v] as [string, number]),
          ["Analyst verdicts", Object.entries(r.alerts.dispositions).map(([k, v]) => `${k}: ${v}`).join(" · ") || "—"]]} /></Card>
      </div>
      {!!r.gaps.gaps.length && <details><summary className="cursor-pointer text-sm text-slate-300">Data gaps ({r.gaps.gaps.length})</summary>
        <table className="tbl mt-2"><thead><tr><th>From (UTC)</th><th>To</th><th>Length</th></tr></thead><tbody>{r.gaps.gaps.map((g) => <tr key={g.from}><td className="text-xs">{fmt.utc(g.from)}</td><td className="text-xs">{fmt.utc(g.to)}</td><td>{dur(g.seconds)}</td></tr>)}</tbody></table></details>}
      {!!Object.keys(r.delivery.reject_reasons ?? {}).length && <details><summary className="cursor-pointer text-sm text-slate-300">Rejected-record reasons</summary><JsonView value={r.delivery.reject_reasons} /></details>}
      <Note>{r.limitations.join(" ")}</Note>
    </div>
  );
}

export default function FieldValidation() {
  const { can } = useAuth();
  const { data: pipe, error } = usePolling<Pipeline>("/api/live/pipeline?hours=24", 10000);
  const { data: devs } = useApi<Device[]>("/api/live/devices");
  const sessions = useApi<Sess[]>("/api/field/sessions");
  const { data: cases } = useApi<Case[]>(can("investigator") ? "/api/forensics/cases" : null);
  const [sel, setSel] = useState<number | null>(null);
  const report = usePolling<Report>(sel ? `/api/field/sessions/${sel}/report` : null, 15000, [sel]);
  const [caseId, setCaseId] = useState("");
  const create = useAction(async (f: FormData) => {
    const b: Record<string, unknown> = Object.fromEntries([...f.entries()].filter(([, v]) => v !== ""));
    b.device_id = Number(b.device_id);
    if (b.interval_s) b.interval_s = Number(b.interval_s);
    const back = Number(b.back_minutes ?? 0);
    delete b.back_minutes;
    if (back > 0) b.started_at = new Date(Date.now() - back * 60000).toISOString();
    const s = await api.post<Sess>("/api/field/sessions", b);
    sessions.reload();
    setSel(s.id);
    return s;
  });
  const stop = useAction(async (id: number) => { await api.post(`/api/field/sessions/${id}/stop`); sessions.reload(); });
  const toCase = useAction(async (id: number) => {
    const r = await api.post<{ evidence_number: string; sha256: string }>(`/api/field/sessions/${id}/to-case`, { case_id: Number(caseId) });
    sessions.reload();
    return r;
  });
  const verify = useAction(async (f: File) => { const fd = new FormData(); fd.append("file", f); return api.upload<Verify>("/api/field/verify-export", fd); });
  const cur = sessions.data?.find((s) => s.id === sel);
  const t = pipe?.totals;
  const phones = (devs ?? []).filter((d) => d.kind === "phone");
  return (
    <Page title="Field Validation" subtitle="Data quality of your real sensor streams and named field-test sessions: completeness, GPS and cellular-API availability, missing fields, delivery, gaps, latency and agent health — with a signed, verifiable export.">
      <ErrorBox error={error} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Active sensors (24 h)" value={pipe ? pipe.devices.filter((d) => d.accepted > 0 || d.heartbeats > 0).length : "—"} hint={`${pipe?.devices.length ?? 0} registered`} />
        <Stat label="Observations accepted" value={t?.accepted ?? "—"} hint="last 24 h" />
        <Stat label="Ingest success rate" value={pct(t?.ingest_success_rate)} tone={t && t.ingest_success_rate !== null && t.ingest_success_rate < 0.99 ? "warn" : "default"} />
        <Stat label="Duplicates (re-sent)" value={t?.duplicates ?? "—"} hint="recognised, stored once" />
        <Stat label="Rejected" value={t?.rejected ?? "—"} tone={t?.rejected ? "warn" : "default"} hint="kept with reason" />
        <Stat label="Missing sequence numbers" value={t?.seq_gaps ?? "—"} tone={t?.seq_gaps ? "bad" : "default"} hint="created by agent, never received" />
      </div>
      <Card title="Sensor health (last 24 h)" className="mt-4">
        {pipe?.devices.length ? <div className="overflow-x-auto"><table className="tbl"><thead><tr><th>Sensor</th><th>Last seen</th><th>Accepted</th><th>Success</th><th>Dup</th><th>Rejected</th><th>Seq gaps</th><th>Latency p50/p95</th><th>Gaps</th><th>Queue</th><th>Clock</th><th>Cell info / GPS</th><th>Battery</th><th>Last error</th></tr></thead>
          <tbody>{pipe.devices.map((p) => <SensorHealth key={p.device_id} p={p} />)}</tbody></table></div>
          : <p className="text-sm text-slate-500">No sensors yet. Register one in Live Monitor and run <span className="mono">cellguard_agent.py doctor</span> on it first.</p>}
        <p className="mt-2 text-xs text-slate-500">Heartbeat values (queue, battery, cell-info and GPS status, clock offset) are reported by agent v2.4 every few captures. Latency is observation time on the phone → receipt at the server, so it includes time spent queued while offline. Replayed records are excluded from latency and gaps.</p>
      </Card>
      {can("analyst") && <RejectedRecords names={Object.fromEntries((pipe?.devices ?? []).map((d) => [d.device_id, d.device]))} />}

      <div className="mt-4 grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
        <div className="space-y-4">
          <Card title="Field-test sessions">
            {sessions.loading && <Loading />}
            {sessions.data?.length ? <table className="tbl"><thead><tr><th>#</th><th>Session</th><th>Records</th><th /></tr></thead>
              <tbody>{sessions.data.map((s) => <tr key={s.id} className={`cursor-pointer ${s.id === sel ? "bg-sky-950/40" : ""}`} onClick={() => setSel(s.id)}>
                <td>{s.id}</td><td>{s.name}<div className="text-[10px] text-slate-500">{s.device} · {s.mode} · {fmt.utc(s.started_at)}</div></td><td>{s.observations}</td>
                <td>{s.running ? <Pill tone="green">running</Pill> : <Pill>ended</Pill>}{s.evidence_id && <div className="text-[10px] text-emerald-300">in case #{s.case_id}</div>}</td></tr>)}</tbody></table>
              : !sessions.loading && <p className="text-sm text-slate-500">No sessions yet. A session selects the observations of one device over a time window; it does not change how data is collected.</p>}
          </Card>
          {can("analyst") && <Card title="Start a session">
            <form className="space-y-2" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); create.run(new FormData(e.currentTarget)); }}>
              <input className="input" name="name" placeholder="name, e.g. Walk test campus 12 Dec" required minLength={3} maxLength={128} pattern="[A-Za-z0-9_.,:()/ \-]+" title="letters, digits, spaces and . , : ( ) / _ -" />
              <select className="input" name="device_id" required defaultValue=""><option value="" disabled>authorized test device…</option>{phones.map((d) => <option key={d.id} value={d.id}>{d.name}{d.online ? " (online)" : ""}</option>)}</select>
              <div className="grid grid-cols-2 gap-2">
                <select className="input" name="mode" defaultValue="moving"><option value="moving">moving (walk/drive)</option><option value="stationary">stationary</option></select>
                <input className="input" name="interval_s" type="number" min={5} max={3600} placeholder="agent interval s (15)" />
              </div>
              <input className="input" name="test_area" placeholder="test area (e.g. campus north gate)" maxLength={255} />
              <input className="input" name="authorization_ref" placeholder="authorization (e.g. own phone and SIM)" required minLength={3} />
              <label className="block"><span className="label">Include data from the last … minutes</span><input className="input" name="back_minutes" type="number" min={0} max={1440} defaultValue={0} /></label>
              <textarea className="input" name="notes" placeholder="notes (weather, phone model, Android version, indoor/outdoor…)" rows={2} />
              <button className="btn" disabled={create.busy || !phones.length}>Start session</button>
              <ErrorBox error={create.error} />
            </form>
          </Card>}
          {can("analyst") && <Card title="Verify an export">
            <input type="file" accept=".zip" className="text-xs" onChange={(e) => e.target.files?.[0] && verify.run(e.target.files[0])} />
            <ErrorBox error={verify.error} />
            {verify.result && <div className="mt-2 space-y-1 text-xs">
              <Pill tone={verify.result.valid ? "green" : "red"}>{verify.result.valid ? "VALID — unchanged since export" : "NOT VALID — modified or not signed by this server"}</Pill>
              {verify.result.checks.map((c) => <div key={c.check} className={c.ok ? "text-emerald-300" : "text-rose-300"}>{c.ok ? "✓" : "✗"} {c.check} {c.detail && <span className="text-slate-500">{c.detail}</span>}</div>)}
              <p className="text-slate-500">{verify.result.statement}</p></div>}
          </Card>}
        </div>
        <div className="space-y-4">
          {cur ? <Card title={`Session #${cur.id}: ${cur.name}`} right={<>
            {cur.running && can("analyst") && <button className="btn-ghost text-xs" onClick={() => stop.run(cur.id)}>Stop</button>}
            {can("investigator") && <button className="btn text-xs" onClick={() => download(`/api/field/sessions/${cur.id}/export.zip`, `field-session-${cur.id}.zip`)}>Export (JSONL + CSV + signed manifest)</button>}</>}>
            <div className="mb-3 text-xs text-slate-400">{cur.device} · authorization: {cur.authorization_ref} · area: {cur.test_area || "—"} · by {cur.created_by}</div>
            <ErrorBox error={stop.error ?? report.error} />
            {report.data ? <ReportView r={report.data} /> : <Loading what="Building quality report" />}
            {can("investigator") && <div className="mt-3 flex flex-wrap items-end gap-2 border-t border-slate-800 pt-3">
              <label className="block"><span className="label">Preserve as evidence in case</span>
                <select className="input w-64" value={caseId} onChange={(e) => setCaseId(e.target.value)}><option value="">choose a case…</option>
                  {(cases ?? []).filter((c) => c.status !== "closed").map((c) => <option key={c.id} value={c.id}>{c.case_number} {c.title}</option>)}</select></label>
              <button className="btn" disabled={!caseId || toCase.busy} onClick={() => toCase.run(cur.id)}>Send to case</button>
              {toCase.result && <Pill tone="green">evidence {toCase.result.evidence_number} · sha256 {toCase.result.sha256.slice(0, 12)}…</Pill>}
              <ErrorBox error={toCase.error} /></div>}
          </Card> : <Card><p className="text-sm text-slate-400">Select or start a session to see its data-quality report. For a genuine field validation: run <span className="mono">cellguard_agent.py doctor</span> on the phone, start a session here, walk or drive the test area with the agent running, then stop the session and export it.</p></Card>}
        </div>
      </div>
    </Page>
  );
}

interface Rej { id: number; device_id: number; batch_id: string | null; event_id: string | null; received_at: string; reason: string; raw: unknown; raw_sha256: string | null }

function RejectedRecords({ names }: { names: Record<number, string> }) {
  const { data, error } = useApi<Rej[]>("/api/live/rejected?limit=100");
  const [open, setOpen] = useState<number | null>(null);
  if (!data?.length && !error) return null;
  return (
    <Card title={`Rejected records (latest ${data?.length ?? 0})`} className="mt-4">
      <ErrorBox error={error} />
      <div className="max-h-72 overflow-auto"><table className="tbl"><thead><tr><th>Received (UTC)</th><th>Sensor</th><th>Event</th><th>Reason</th><th>Raw SHA-256</th><th /></tr></thead>
        <tbody>{data?.map((r) => <tr key={r.id}><td className="whitespace-nowrap text-xs">{fmt.utc(r.received_at)}</td><td className="text-xs">{names[r.device_id] ?? `#${r.device_id}`}</td>
          <td className="mono text-[10px]">{r.event_id ?? "—"}</td><td className="text-xs text-amber-300">{r.reason}</td><td className="mono text-[10px]">{r.raw_sha256?.slice(0, 16) ?? "—"}</td>
          <td><button className="text-xs text-sky-300" onClick={() => setOpen(open === r.id ? null : r.id)}>{open === r.id ? "hide" : "raw"}</button></td></tr>)}</tbody></table></div>
      {open != null && <div className="mt-2"><JsonView value={data?.find((r) => r.id === open)?.raw} /></div>}
      <p className="mt-2 text-xs text-slate-500">Rejected records are never stored as observations. Their raw payload is kept (identity fields redacted) with its hash; the agent keeps them in its local "refused" list instead of retrying forever.</p>
    </Card>
  );
}

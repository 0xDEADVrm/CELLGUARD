import { Link } from "react-router-dom";
import { Card, ErrorBox, Loading, Note, Page, Pill, Plot, Severity, Stat } from "../components/ui";
import { fmt } from "../lib/api";
import { useApi } from "../lib/hooks";

interface OverviewData {
  sources: { name: string; type: string; trust_level: string; last_sync: string; age_hours: number }[];
  counts: Record<string, number>;
  measurement_latest: string | null;
  lab: { runs: number; passed: number };
  model: { algorithm: string; trained_at: string; test_f1: number; test_fpr: number } | null;
  validation: { checks: number; passed: number; failed: string[]; run_at?: string } | null;
  recent_alerts: { id: number; severity: string; title: string; category: string; created_at: string; status: string }[];
  environments: string[];
  installation?: { mode: string; demo_data: boolean };
  live?: { devices: number; online: number; observations: number; sweeps: number };
}

export default function Overview() {
  const { data: d, error } = useApi<OverviewData>("/api/overview");
  const { data: st } = useApi<{ by_severity: Record<string, number>; by_category: Record<string, number> }>("/api/alerts/stats");
  const { data: health } = useApi<{ status: string; database: boolean; version: string; component?: string; framework?: string; engine?: { status: string; reachable: boolean } }>("/api/health");
  if (error) return <ErrorBox error={error} />;
  if (!d) return <Loading />;
  return (
    <Page title="Overview Dashboard" subtitle="System health, live sensors, data-source freshness, network reference, alerts, cases and lab status.">
      <Note>{d.installation?.demo_data ? "Demo installation" : "Live installation (no demo data)"}. Data environments in use: {d.environments.join("; ")}. Every result is labelled with its environment and data status (VERIFIED_SOURCE, DERIVED, ESTIMATED, SIMULATED).
        {!d.installation?.demo_data && !d.counts.cells && !d.live?.devices && <> Nothing has been loaded yet: register sensors in <Link className="text-sky-300" to="/live">Live Monitor</Link> and import or fetch reference towers.</>}</Note>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
        <Stat label="Service" value={health?.status ?? "…"} tone={health?.status === "ok" ? "good" : "warn"} hint={health ? `v${health.version} · DB ${health.database ? "ok" : "down"}${health.engine ? ` · ${health.framework ?? "gateway"} + engine ${health.engine.reachable ? health.engine.status : "down"}` : ""}` : ""} />
        <Stat label="Sites / cells" value={`${d.counts.sites} / ${d.counts.cells}`} hint={d.installation?.demo_data ? "digital twin + imports" : "reference + seen live"} />
        <Stat label="Measurements" value={d.counts.measurements.toLocaleString()} hint={`latest ${fmt.utc(d.measurement_latest)}`} />
        <Stat label="Signal captures" value={d.counts.captures} />
        <Stat label="Open alerts" value={d.counts.open_alerts} tone={d.counts.open_alerts ? "warn" : "good"} />
        <Stat label="Open cases" value={d.counts.open_cases} />
        <Stat label="Lab runs passed" value={`${d.lab.passed}/${d.lab.runs}`} tone={d.lab.passed === d.lab.runs ? "good" : "warn"} hint="last 50 runs" />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Alerts by severity">
          {st && !Object.keys(st.by_severity).length && <p className="text-sm text-slate-500">No alerts yet.</p>}
          {st && !!Object.keys(st.by_severity).length && <Plot height={240} data={[{ type: "bar", x: ["critical", "high", "medium", "low"], y: ["critical", "high", "medium", "low"].map((k) => st.by_severity[k] ?? 0), marker: { color: ["#7f1d1d", "#e11d48", "#f59e0b", "#0ea5e9"] } }]} layout={{ margin: { l: 35, r: 10, t: 10, b: 30 } }} />}
        </Card>
        <Card title="Alerts by category">
          {st && !Object.keys(st.by_category).length && <p className="text-sm text-slate-500">No alerts yet.</p>}
          {st && !!Object.keys(st.by_category).length && <Plot height={240} data={[{ type: "pie", hole: 0.55, labels: Object.keys(st.by_category), values: Object.values(st.by_category), textinfo: "value" }]} layout={{ margin: { l: 10, r: 10, t: 10, b: 10 }, showlegend: true, legend: { font: { size: 9 } } }} />}
        </Card>
        <Card title="Accuracy & validation status">
          <div className="space-y-3 text-sm">
            {d.validation ? (
              <div>Scientific validation suite: <b className={d.validation.failed.length ? "text-amber-300" : "text-emerald-300"}>{d.validation.passed}/{d.validation.checks} checks passed</b>
                <div className="text-xs text-slate-500">run {fmt.utc(d.validation.run_at)}</div></div>
            ) : <div className="text-slate-400">Validation not run yet.</div>}
            {d.model ? (
              <div>Active anomaly model: <b>rules + {d.model.algorithm}</b><br />
                held-out test F1 <b>{fmt.num(d.model.test_f1, 3)}</b>, FPR <b>{fmt.num(d.model.test_fpr * 100, 2)}%</b>
                <div className="text-xs text-slate-500">synthetic benchmark only · trained {fmt.utc(d.model.trained_at)}</div></div>
            ) : <div className="text-slate-400">No model trained.</div>}
            <Link to="/reports" className="btn-ghost">Open validation report →</Link>
          </div>
        </Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Recent alerts" right={<Link className="text-xs text-sky-400" to="/alerts">all alerts →</Link>}>
          <table className="tbl">
            <thead><tr><th>Severity</th><th>Title</th><th>UTC</th><th>Status</th></tr></thead>
            <tbody>{d.recent_alerts.map((a) => (
              <tr key={a.id}><td><Severity s={a.severity} /></td><td>{a.title}<div className="text-[11px] text-slate-500">{a.category}</div></td><td className="whitespace-nowrap text-xs">{fmt.utc(a.created_at)}</td><td><Pill>{a.status}</Pill></td></tr>
            ))}</tbody>
          </table>
        </Card>
        <Card title="Data sources & freshness">
          <table className="tbl">
            <thead><tr><th>Source</th><th>Type</th><th>Trust</th><th>Last sync (UTC)</th><th>Age</th></tr></thead>
            <tbody>{d.sources.map((s) => (
              <tr key={s.name}><td>{s.name}</td><td>{s.type}</td><td>{s.trust_level}</td><td className="text-xs">{fmt.utc(s.last_sync)}</td>
                <td><Pill tone={s.age_hours > 168 ? "amber" : "green"}>{s.age_hours} h</Pill></td></tr>
            ))}</tbody>
          </table>
          <p className="mt-2 text-xs text-slate-500">Sources older than 7 days are flagged as stale. Missing data is shown as missing, never as zero.</p>
        </Card>
      </div>
    </Page>
  );
}

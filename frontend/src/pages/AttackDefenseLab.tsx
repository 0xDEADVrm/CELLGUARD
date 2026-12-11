import { useState } from "react";
import { Card, ErrorBox, JsonView, Note, Page, Pill } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface Sc { key: string; name: string; observe: string; defense: string; version: string; safety_scope: string }
interface Run { run_id: number; scenario: string; name: string; passed: boolean; expected_detection: string; observed_detection: string; detection_latency_ms: number | null; timeline: { t_ms: number; actor: string; event: string; kind: string; detail: Record<string, unknown> }[]; alerts_created: number[]; safety_scope: string }

const KIND: Record<string, string> = { attack: "border-rose-700 bg-rose-950/30", detect: "border-emerald-700 bg-emerald-950/30", info: "border-slate-800" };

export default function AttackDefenseLab() {
  const { can } = useAuth();
  const { data: sc } = useApi<Sc[]>("/api/lab/scenarios");
  const { data: runs, reload } = useApi<{ id: number; scenario_key: string; passed: boolean; started_at: string; detection_latency_ms: number | null; run_by: string }[]>("/api/lab/runs");
  const [cur, setCur] = useState<Run | null>(null);
  const [all, setAll] = useState<Record<string, boolean>>({});
  const run = useAction(async (k: string) => { const r = await api.post<Run>(`/api/lab/scenarios/${k}/run`); setCur(r); setAll((a) => ({ ...a, [k]: r.passed })); reload(); return r; });
  const runAll = async () => { for (const s of sc ?? []) await run.run(s.key); };
  return (
    <Page title="Attack & Defense Laboratory" subtitle="Repeatable red-team/blue-team exercises. Each scenario resets to a known state, runs only against isolated targets, records a timeline and compares expected vs observed detection."
      actions={can("analyst") && <button className="btn" disabled={run.busy} onClick={runAll}>Run all scenarios</button>}>
      <Note tone="warn">Safety scope: in-process toy services, 127.0.0.1 loopback TLS and synthetic RF/telemetry only. No transmission, jamming, interception or contact with external hosts.</Note>
      <ErrorBox error={run.error} />
      <div className="grid gap-4 xl:grid-cols-[1fr_1fr]">
        <Card title="Scenario catalogue">
          <table className="tbl"><thead><tr><th>Scenario</th><th>Learner observes</th><th>Defense</th><th /></tr></thead>
            <tbody>{sc?.map((s) => (
              <tr key={s.key}><td className="font-semibold">{s.name}{s.key in all && <div>{all[s.key] ? <Pill tone="green">passed</Pill> : <Pill tone="red">failed</Pill>}</div>}</td><td className="text-xs">{s.observe}</td><td className="text-xs text-emerald-300">{s.defense}</td>
                <td><button className="btn-ghost" disabled={!can("analyst") || run.busy} onClick={() => run.run(s.key)}>Run</button></td></tr>))}</tbody></table>
        </Card>
        <Card title={cur ? `Run #${cur.run_id}: ${cur.name}` : "Run timeline"} right={cur && (cur.passed ? <Pill tone="green">expected detection observed</Pill> : <Pill tone="red">NOT detected</Pill>)}>
          {!cur ? <p className="text-sm text-slate-400">Run a scenario to see its timeline.</p> : (
            <div className="space-y-2">
              <div className="text-xs text-slate-400">Expected: <span className="text-slate-200">{cur.expected_detection}</span><br />Observed: <span className="text-slate-200">{cur.observed_detection}</span><br />Detection latency (attack → first detection): <b className="text-sky-300">{fmt.num(cur.detection_latency_ms, 3)} ms</b> (wall clock, this host)</div>
              <ol className="space-y-1.5">{cur.timeline.map((e, i) => (
                <li key={i} className={`rounded-lg border p-2 text-sm ${KIND[e.kind]}`}>
                  <div className="flex justify-between"><span><b>{e.actor}</b> — {e.event}</span><span className="text-xs text-slate-500">+{e.t_ms} ms</span></div>
                  {Object.keys(e.detail).length > 0 && <details className="mt-1"><summary className="cursor-pointer text-xs text-slate-400">telemetry</summary><JsonView value={e.detail} /></details>}
                </li>))}</ol>
              {cur.alerts_created.length > 0 && <Note>Alerts: {cur.alerts_created.map((a) => `#${a}`).join(", ")}</Note>}
            </div>
          )}
        </Card>
      </div>
      <Card title="Run history">
        <table className="tbl"><thead><tr><th>#</th><th>Scenario</th><th>Result</th><th>Latency</th><th>Started (UTC)</th><th>By</th></tr></thead>
          <tbody>{runs?.slice(0, 30).map((r) => <tr key={r.id}><td>{r.id}</td><td>{r.scenario_key}</td><td>{r.passed ? <Pill tone="green">pass</Pill> : <Pill tone="red">fail</Pill>}</td><td>{fmt.num(r.detection_latency_ms, 3)} ms</td><td className="text-xs">{fmt.utc(r.started_at)}</td><td>{r.run_by}</td></tr>)}</tbody></table>
      </Card>
    </Page>
  );
}

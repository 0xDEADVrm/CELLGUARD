import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ExplainPanel } from "../components/Explain";
import { Card, DataStatus, ErrorBox, JsonView, KV, Loading, Page, Pill, Severity } from "../components/ui";
import { api, download, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";

export interface Alert { id: number; category: string; severity: string; title: string; classification: string; score: number | null; score_kind: string; confidence: string; explanation: string; recommended_action: string; telemetry: Record<string, unknown>; evidence_refs: unknown[]; detector: string; detector_version: string; data_status: string; status: string; disposition: string | null; analyst_note: string | null; created_at: string; observation_start: string | null; observation_end: string | null; case_id: number | null }

export default function AlertCenter() {
  const { can } = useAuth();
  const nav = useNavigate();
  const [f, setF] = useState({ severity: "", category: "", status: "", confidence: "" });
  const q = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][]).toString();
  const { data, error, reload } = useApi<{ total: number; items: Alert[] }>(`/api/alerts?${q}&limit=500`, [q]);
  const { data: cases } = useApi<{ id: number; case_number: string; title: string; status: string }[]>("/api/forensics/cases");
  const [sel, setSel] = useState<Alert | null>(null);
  const [note, setNote] = useState("");
  const upd = useAction(async (body: Record<string, string>) => { const a = await api.patch<Alert>(`/api/alerts/${sel!.id}`, body); setSel(a); reload(); });
  const link = useAction(async (caseId: number) => { await api.post(`/api/forensics/cases/${caseId}/evidence/from-alert/${sel!.id}`); nav("/forensics"); });
  const cats = ["RF_ANOMALY", "FREQUENCY_ANOMALY", "NETWORK_IDENTITY", "PROTOCOL_SECURITY", "NETWORK_SECURITY", "CERTIFICATE", "SOURCE_LOCALIZATION", "FORENSICS"];
  return (
    <Page title="Alert Center" subtitle="Unified alerts with severity, detection reason, telemetry, confidence and recommended action. Analysts record the disposition; nothing is labelled as an attack automatically."
      actions={<><button className="btn-ghost" onClick={() => download("/api/reports/alerts.csv", "cellguard-alerts.csv")}>CSV</button><button className="btn-ghost" onClick={() => download("/api/reports/alerts.pdf", "cellguard-alerts.pdf")}>PDF</button></>}>
      <Card>
        <div className="flex flex-wrap gap-3">
          {([["severity", ["critical", "high", "medium", "low"]], ["category", cats], ["status", ["open", "acknowledged", "resolved"]], ["confidence", ["high", "medium", "low"]]] as const).map(([k, opts]) => (
            <label key={k}><span className="label">{k}</span><select className="input" value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })}><option value="">All</option>{opts.map((o) => <option key={o}>{o}</option>)}</select></label>))}
          <div className="self-end text-sm text-slate-400">{data?.total ?? 0} alerts</div>
        </div>
      </Card>
      <ErrorBox error={error} />
      <div className="grid gap-4 xl:grid-cols-[1fr_480px]">
        <Card>
          {!data ? <Loading /> : (
            <div className="max-h-[70vh] overflow-y-auto"><table className="tbl"><thead><tr><th>#</th><th>Sev.</th><th>Title</th><th>Category</th><th>Conf.</th><th>Status</th><th>UTC</th></tr></thead>
              <tbody>{data.items.map((a) => (
                <tr key={a.id} onClick={() => { setSel(a); setNote(a.analyst_note ?? ""); }} className={`cursor-pointer hover:bg-slate-800/40 ${sel?.id === a.id ? "bg-sky-950/40" : ""}`}>
                  <td>{a.id}</td><td><Severity s={a.severity} /></td><td>{a.title}<div className="text-[11px] text-slate-500">{a.classification.replaceAll("_", " ").toLowerCase()}{a.disposition && ` · ${a.disposition}`}</div></td><td className="text-xs">{a.category}</td><td className="text-xs">{a.confidence}</td><td><Pill tone={a.status === "open" ? "amber" : a.status === "resolved" ? "green" : "sky"}>{a.status}</Pill></td><td className="whitespace-nowrap text-xs">{fmt.utc(a.created_at)}</td></tr>))}</tbody></table></div>
          )}
        </Card>
        {sel ? (
          <Card title={`Alert #${sel.id}`} right={<><Severity s={sel.severity} /><DataStatus s={sel.data_status} /></>}>
            <h3 className="mb-2 font-semibold">{sel.title}</h3>
            <KV rows={[["Classification", <Pill key="c" tone={sel.classification === "CONFIRMED_INCIDENT" ? "red" : "slate"}>{sel.classification}</Pill>], ["Detection reason", sel.explanation],
              ["Score", sel.score !== null ? `${fmt.num(sel.score, 3)} (${sel.score_kind}${sel.score_kind === "ranking" ? " — not a probability" : ""})` : "rule-based"], ["Confidence", sel.confidence],
              ["Detector", `${sel.detector} v${sel.detector_version}`], ["Created (UTC)", fmt.utc(sel.created_at)], ["Observation window", sel.observation_start ? `${fmt.utc(sel.observation_start)} → ${fmt.utc(sel.observation_end)}` : "—"],
              ["Recommended action", <span key="r" className="text-emerald-300">{sel.recommended_action}</span>], ["Case", sel.case_id ? `#${sel.case_id}` : "—"]]} />
            <details className="mt-2" open={sel.detector.startsWith("live:") || !!sel.telemetry?.model_id}><summary className="cursor-pointer text-sm font-semibold text-sky-200">Why this alert?</summary><div className="mt-2"><ExplainPanel key={sel.id} alertId={sel.id} /></div></details>
            <details className="mt-2"><summary className="cursor-pointer text-sm text-slate-300">Related telemetry & evidence references</summary><JsonView value={{ telemetry: sel.telemetry, evidence_refs: sel.evidence_refs }} /></details>
            {can("analyst") && (
              <div className="mt-3 space-y-2 border-t border-slate-800 pt-3">
                <div className="label">Analyst disposition</div>
                <div className="flex flex-wrap gap-1">{["acknowledged", "resolved"].map((s) => <button key={s} className="btn-ghost" onClick={() => upd.run({ status: s })}>{s}</button>)}</div>
                <div className="flex flex-wrap gap-1">{["true_positive", "false_positive", "benign", "needs_more_data", "confirmed_incident"].map((d) => <button key={d} className={d === "confirmed_incident" ? "btn-danger" : "btn-ghost"} onClick={() => upd.run({ disposition: d })}>{d.replaceAll("_", " ")}</button>)}</div>
                <textarea className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Analyst note" />
                <button className="btn" onClick={() => upd.run({ analyst_note: note })}>Save note</button>
                <ErrorBox error={upd.error} />
              </div>)}
            {can("investigator") && cases && (
              <div className="mt-3 border-t border-slate-800 pt-3"><div className="label">Preserve as evidence in case</div>
                <div className="flex flex-wrap gap-1">{cases.filter((c) => c.status !== "closed").map((c) => <button key={c.id} className="btn-ghost" onClick={() => link.run(c.id)}>{c.case_number}</button>)}</div><ErrorBox error={link.error} /></div>)}
          </Card>
        ) : <Card><p className="text-sm text-slate-400">Select an alert to review telemetry, record a disposition or preserve it as evidence.</p></Card>}
      </div>
    </Page>
  );
}

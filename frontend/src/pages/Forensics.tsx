import { useEffect, useState, type FormEvent } from "react";
import { Card, DataStatus, ErrorBox, KV, Note, Page, Pill, Severity } from "../components/ui";
import { api, download, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface Case { id: number; case_number: string; title: string; purpose: string; authorization_ref: string; scope: string; investigator_role: string; created_by: string; created_at: string; status: string; evidence_count: number }
interface Ev { id: number; evidence_number: string; description: string; source: string; collection_method: string; tool: string; time_source: string; original_filename: string; size_bytes: number; sha256: string; acquired_at: string; acquired_by: string; limitations: string; data_status: string }
interface CaseFull extends Case { evidence: Ev[]; notes: { id: number; author: string; text: string; created_at: string }[]; alerts: { id: number; title: string; severity: string; classification: string; disposition: string | null }[] }
interface Custody { events: { id: number; actor: string; action: string; timestamp_utc: string; notes: string; hash_at_event: string | null; event_hash: string; previous_event_hash: string }[]; chain: { valid: boolean; events: number } }

export default function Forensics() {
  const { can } = useAuth();
  const { data: cases, reload } = useApi<Case[]>("/api/forensics/cases");
  const [sel, setSel] = useState<number | null>(null);
  useEffect(() => { if (cases?.length && sel === null) setSel(cases[0].id); }, [cases, sel]);
  const { data: c, reload: reloadCase } = useApi<CaseFull>(sel ? `/api/forensics/cases/${sel}` : null, [sel]);
  const { data: sessions } = useApi<{ id: number; name: string; device: string; started_at: string; ended_at: string | null; observations: number; case_id: number | null; evidence_id: number | null }[]>("/api/field/sessions");
  const linkedSessions = (sessions ?? []).filter((x) => x.case_id === sel);
  const [cust, setCust] = useState<{ id: number; data: Custody } | null>(null);
  const [ver, setVer] = useState<Record<number, { match: boolean; actual: string | null; note: string }>>({});
  const create = useAction(async (f: FormData) => { const r = await api.post<Case>("/api/forensics/cases", Object.fromEntries(f)); reload(); setSel(r.id); });
  const upload = useAction(async (f: FormData) => { await api.upload(`/api/forensics/cases/${sel}/evidence`, f); reloadCase(); });
  const verify = useAction(async (id: number) => { const r = await api.post<{ match: boolean; actual: string | null; note: string }>(`/api/forensics/evidence/${id}/verify`); setVer((v) => ({ ...v, [id]: r })); showCustody(id); });
  const showCustody = async (id: number) => setCust({ id, data: await api.get<Custody>(`/api/forensics/evidence/${id}/custody`) });
  const note = useAction(async (t: string) => { await api.post(`/api/forensics/cases/${sel}/notes`, { text: t }); reloadCase(); });
  const status = useAction(async (s: string) => { await api.patch(`/api/forensics/cases/${sel}`, { status: s }); reloadCase(); reload(); });
  const [noteText, setNoteText] = useState("");
  return (
    <Page title="Digital Forensics & Evidence Management" subtitle="Cases, write-once evidence with SHA-256 at acquisition, re-verification, hash-chained chain of custody, notes and signed export bundles.">
      <Note>A SHA-256 match shows the stored bytes equal the bytes hashed at acquisition. It does not establish who created the file, whether its content is true, or legal admissibility. Under the Bharatiya Sakshya Adhiniyam, 2023, electronic records need the required certificate, a documented procedure and competent testimony.</Note>
      <div className="grid gap-4 xl:grid-cols-[340px_1fr]">
        <div className="space-y-4">
          <Card title="Cases">
            <ul className="space-y-1">{cases?.map((x) => (
              <li key={x.id}><button onClick={() => { setSel(x.id); setCust(null); }} className={`w-full rounded-lg px-2 py-1.5 text-left text-sm ${x.id === sel ? "bg-sky-900/40" : "hover:bg-slate-800/60"}`}>
                <div className="flex justify-between"><span className="mono">{x.case_number}</span><Pill>{x.status}</Pill></div><div className="truncate text-slate-300">{x.title}</div><div className="text-xs text-slate-500">{x.evidence_count} evidence items</div></button></li>))}</ul>
          </Card>
          {can("investigator") && (
            <Card title="New case">
              <form className="space-y-2" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); create.run(new FormData(e.currentTarget)); e.currentTarget.reset(); }}>
                <input className="input" name="title" placeholder="Title" required minLength={3} />
                <textarea className="input" name="purpose" placeholder="Purpose" required minLength={3} />
                <input className="input" name="authorization_ref" placeholder="Authorization reference (required)" required minLength={3} />
                <textarea className="input" name="scope" placeholder="Scope" required minLength={3} />
                <button className="btn">Create case</button><ErrorBox error={create.error} />
              </form>
            </Card>
          )}
        </div>
        {c && (
          <div className="space-y-4">
            <Card title={<span><span className="mono">{c.case_number}</span> — {c.title}</span>} right={<>
              <button className="btn-ghost" onClick={() => download(`/api/forensics/cases/${c.id}/report.pdf`, `${c.case_number}-report.pdf`)}>PDF report</button>
              {can("investigator") && <button className="btn" onClick={() => download(`/api/forensics/cases/${c.id}/export.zip`, `${c.case_number}-evidence.zip`).then(reloadCase)}>Export signed bundle</button>}</>}>
              <KV rows={[["Purpose", c.purpose], ["Authorization", c.authorization_ref], ["Scope", c.scope], ["Created", `${fmt.utc(c.created_at)} by ${c.created_by} (${c.investigator_role})`],
                ["Status", <span key="s" className="flex gap-2"><Pill>{c.status}</Pill>{can("investigator") && ["open", "under_review", "closed"].filter((s) => s !== c.status).map((s) => <button key={s} className="text-xs text-sky-400" onClick={() => status.run(s)}>→ {s}</button>)}</span>]]} />
            </Card>
            <Card title={`Evidence (${c.evidence.length})`}>
              <div className="overflow-x-auto"><table className="tbl"><thead><tr><th>Evidence #</th><th>Description / source</th><th>Method / tool</th><th>Acquired (UTC)</th><th>SHA-256</th><th /></tr></thead>
                <tbody>{c.evidence.map((e) => (
                  <tr key={e.id}><td className="mono">{e.evidence_number}<div><DataStatus s={e.data_status} /></div></td><td>{e.description}<div className="text-xs text-slate-500">{e.source} · {e.original_filename} · {e.size_bytes} B</div>{e.limitations && <div className="text-xs text-amber-300/80">Limitations: {e.limitations}</div>}</td>
                    <td className="text-xs">{e.collection_method}<div className="text-slate-500">{e.tool} · {e.time_source}</div></td><td className="text-xs">{fmt.utc(e.acquired_at)}<div className="text-slate-500">{e.acquired_by}</div></td>
                    <td className="mono max-w-[220px]">{e.sha256}{ver[e.id] && <div className="mt-1">{ver[e.id].match ? <Pill tone="green">integrity verified</Pill> : <Pill tone="red">HASH MISMATCH</Pill>}</div>}</td>
                    <td className="whitespace-nowrap">{can("investigator") && <button className="btn-ghost" onClick={() => verify.run(e.id)}>Verify</button>} <button className="text-xs text-sky-400" onClick={() => showCustody(e.id)}>custody</button></td></tr>))}</tbody></table></div>
              {can("investigator") && c.status !== "closed" && (
                <form className="mt-3 grid gap-2 md:grid-cols-6" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); upload.run(new FormData(e.currentTarget)); e.currentTarget.reset(); }}>
                  <input className="input md:col-span-2" type="file" name="file" required />
                  <input className="input" name="description" placeholder="Description" required minLength={3} />
                  <input className="input" name="source" placeholder="Source (device/system)" required minLength={3} />
                  <input className="input" name="collection_method" placeholder="Collection method" required minLength={3} />
                  <select className="input" name="data_status"><option>SIMULATED</option><option>DERIVED</option><option>ESTIMATED</option><option>VERIFIED_SOURCE</option></select>
                  <input className="input md:col-span-5" name="limitations" placeholder="Known limitations" />
                  <button className="btn">Acquire evidence</button>
                </form>)}
              <ErrorBox error={upload.error || verify.error} />
            </Card>
            {cust && (
              <Card title={`Chain of custody — evidence #${cust.id}`} right={cust.data.chain.valid ? <Pill tone="green">hash chain valid ({cust.data.chain.events} events)</Pill> : <Pill tone="red">CHAIN BROKEN</Pill>}>
                <table className="tbl"><thead><tr><th>UTC</th><th>Actor</th><th>Action</th><th>Notes</th><th>Event hash ← previous</th></tr></thead>
                  <tbody>{cust.data.events.map((e) => <tr key={e.id}><td className="text-xs">{fmt.utc(e.timestamp_utc)}</td><td>{e.actor}</td><td><Pill>{e.action}</Pill></td><td className="text-xs">{e.notes}</td><td className="mono">{e.event_hash.slice(0, 16)}… ← {e.previous_event_hash.slice(0, 10)}…</td></tr>)}</tbody></table>
              </Card>)}
            <div className="grid gap-4 lg:grid-cols-2">
              <Card title="Linked alerts">{c.alerts.length === 0 ? <p className="text-sm text-slate-400">None. Link alerts from the Alert Center.</p> : <ul className="space-y-1 text-sm">{c.alerts.map((a) => <li key={a.id} className="flex items-center gap-2"><Severity s={a.severity} />#{a.id} {a.title} <Pill>{a.disposition ?? a.classification}</Pill></li>)}</ul>}</Card>
              <Card title="Linked field sessions">{linkedSessions.length === 0 ? <p className="text-sm text-slate-400">None. Send a field session to this case from Field Validation.</p> : <ul className="space-y-1 text-sm">{linkedSessions.map((x) => <li key={x.id}>#{x.id} {x.name} · {x.device} · {fmt.utc(x.started_at)} → {x.ended_at ? fmt.utc(x.ended_at) : "running"} · {x.observations} obs{x.evidence_id && <span className="ml-1"><Pill>evidence #{x.evidence_id}</Pill></span>}</li>)}</ul>}
                <p className="mt-1 text-xs text-slate-500">The signed export (raw JSONL + derived observations + manifest) is stored as evidence with its SHA-256; re-verify it with “Verify” above or under Field Validation.</p></Card>
              <Card title="Investigator notes">
                <ul className="mb-2 space-y-1 text-sm">{c.notes.map((n) => <li key={n.id}><span className="text-xs text-slate-500">{fmt.utc(n.created_at)} · {n.author}:</span> {n.text}</li>)}</ul>
                {can("investigator") && <div className="flex gap-2"><input className="input" value={noteText} onChange={(e) => setNoteText(e.target.value)} placeholder="Add note (stored with author + UTC time)" /><button className="btn" disabled={!noteText} onClick={() => { note.run(noteText); setNoteText(""); }}>Add</button></div>}
              </Card>
            </div>
          </div>
        )}
      </div>
    </Page>
  );
}

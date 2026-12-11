import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { Card, ErrorBox, JsonView, KV, Note, Page, Pill } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useAction, useApi } from "../lib/hooks";
import { useAuth } from "../lib/auth";

export default function Admin() {
  const { can } = useAuth();
  const isAdmin = can("admin");
  const { data: users, reload } = useApi<{ id: number; username: string; role: string; is_active: boolean; created_at: string }[]>(isAdmin ? "/api/admin/users" : null);
  const { data: audit } = useApi<{ chain: { valid: boolean; checked: number; broken_at_id: number | null }; events: { id: number; actor: string; action: string; object_type: string; object_id: string | null; outcome: string; timestamp_utc: string; event_hash: string }[] }>(isAdmin ? "/api/admin/audit?limit=300" : null);
  const { data: settings, reload: rs } = useApi<Record<string, { value: Record<string, unknown>; updated_by: string; updated_at: string }>>(isAdmin ? "/api/admin/settings" : null);
  const { data: sys } = useApi<Record<string, unknown>>(isAdmin ? "/api/admin/system" : null);
  const { data: sources } = useApi<{ id: number; name: string; source_type: string; provider: string; license_or_authority_ref: string; trust_level: string; last_sync: string; notes: string }[]>("/api/network/sources");
  const { data: models } = useApi<{ id: number; algorithm: string; version: string; trained_at: string; is_active: boolean; threshold: number; sha256: string }[]>("/api/anomaly/models");
  const add = useAction(async (f: FormData) => { await api.post("/api/admin/users", Object.fromEntries(f)); reload(); });
  const patch = useAction(async (id: number, b: object) => { await api.patch(`/api/admin/users/${id}`, b); reload(); });
  const [ret, setRet] = useState("");
  const save = useAction(async () => { await api.put("/api/admin/settings/retention_policy", { value: JSON.parse(ret) }); rs(); });
  const imp = useAction(async (f: FormData) => api.upload<{ imported: number; rejected: number }>(`/api/network/import/opencellid?license_ref=${encodeURIComponent(String(f.get("license_ref")))}`, f));
  return (
    <Page title="Settings & Administration" subtitle="Users and roles, data sources, retention policy, model versions, calibration references and the tamper-evident audit log.">
      {!isAdmin && <Note tone="warn">Administrative functions require the admin role. Read-only source and model information is shown below.</Note>}
      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Data sources">
          <table className="tbl"><thead><tr><th>Name</th><th>Type</th><th>Trust</th><th>Licence / authority</th><th>Last sync</th></tr></thead>
            <tbody>{sources?.map((s) => <tr key={s.id}><td>{s.name}<div className="text-xs text-slate-500">{s.notes}</div></td><td>{s.source_type}</td><td>{s.trust_level}</td><td className="text-xs">{s.license_or_authority_ref}</td><td className="text-xs">{fmt.utc(s.last_sync)}</td></tr>)}</tbody></table>
          {isAdmin && <form className="mt-3 flex flex-wrap gap-2" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); imp.run(new FormData(e.currentTarget)); }}>
            <input className="input w-60" type="file" name="file" accept=".csv" required /><input className="input w-56" name="license_ref" placeholder="Licence (e.g. CC BY-SA 4.0 OpenCelliD)" required /><button className="btn">Import OpenCelliD CSV</button>
            {imp.result && <Pill tone="green">imported {imp.result.imported}, rejected {imp.result.rejected}</Pill>}<ErrorBox error={imp.error} /></form>}
          <p className="mt-2 text-xs text-slate-500">Imported crowdsourced positions are labelled ESTIMATED. Only import data you are licensed and authorized to use.</p>
        </Card>
        <Card title="Model registry">
          <table className="tbl"><thead><tr><th>#</th><th>Algorithm</th><th>Version</th><th>Trained (UTC)</th><th>Threshold</th><th>File SHA-256</th><th /></tr></thead>
            <tbody>{models?.map((m) => <tr key={m.id}><td>{m.id}</td><td>{m.algorithm}</td><td>{m.version}</td><td className="text-xs">{fmt.utc(m.trained_at)}</td><td>{fmt.num(m.threshold, 4)}</td><td className="mono">{m.sha256?.slice(0, 16)}…</td><td>{m.is_active && <Pill tone="green">active</Pill>}</td></tr>)}</tbody></table>
          <p className="mt-2 text-xs text-slate-500">A model file is loaded only if its SHA-256 matches the registry entry.</p>
        </Card>
        {isAdmin && (
          <>
            <Card title="User activity monitoring" className="xl:col-span-2" right={<Link className="btn" to="/activity">Open User Activity →</Link>}>
              <p className="text-sm text-slate-300">Every signed-in user's pages opened, data viewed, analyses run, files downloaded and uploaded, changes and sign-ins are recorded in a hash-chained activity log. Review them per user, filter, verify the chain and export CSV on the User Activity page.</p>
            </Card>
            <Card title="Users & roles">
              <table className="tbl"><thead><tr><th>User</th><th>Role</th><th>Active</th><th>Created</th></tr></thead>
                <tbody>{users?.map((u) => <tr key={u.id}><td>{u.username}</td><td><select className="input" value={u.role} onChange={(e) => patch.run(u.id, { role: e.target.value })}>{["viewer", "analyst", "investigator", "admin"].map((r) => <option key={r}>{r}</option>)}</select></td>
                  <td><input type="checkbox" checked={u.is_active} onChange={(e) => patch.run(u.id, { is_active: e.target.checked })} /></td><td className="text-xs">{fmt.utc(u.created_at)}</td></tr>)}</tbody></table>
              <form className="mt-3 flex flex-wrap gap-2" onSubmit={(e: FormEvent<HTMLFormElement>) => { e.preventDefault(); add.run(new FormData(e.currentTarget)); e.currentTarget.reset(); }}>
                <input className="input w-36" name="username" placeholder="username" required /><input className="input w-44" type="password" name="password" placeholder="password (≥12 chars)" minLength={12} required />
                <select className="input w-36" name="role">{["viewer", "analyst", "investigator", "admin"].map((r) => <option key={r}>{r}</option>)}</select><button className="btn">Add user</button></form>
              <ErrorBox error={add.error || patch.error} />
              <p className="mt-2 text-xs text-slate-500">Roles: viewer (read) &lt; analyst (run analyses, lab, dispositions) &lt; investigator (cases, evidence, exports) &lt; admin. Passwords are hashed with Argon2id. Accounts lock for 15 min after 5 failed logins.</p>
            </Card>
            <Card title="Retention policy & system">
              <KV rows={Object.entries(sys ?? {}).map(([k, v]) => [k, String(v)])} />
              <div className="mt-3"><span className="label">retention_policy</span>
                {settings?.retention_policy && <JsonView value={settings.retention_policy.value} />}
                <textarea className="input mono mt-2 h-24" placeholder='{"alerts_days": 365, ...}' value={ret} onChange={(e) => setRet(e.target.value)} />
                <button className="btn mt-2" disabled={!ret} onClick={() => save.run()}>Save retention policy</button><ErrorBox error={save.error} /></div>
            </Card>
            <Card title="Audit log (append-only, hash-chained)" className="xl:col-span-2" right={audit && (audit.chain.valid ? <Pill tone="green">chain valid · {audit.chain.checked} events</Pill> : <Pill tone="red">CHAIN BROKEN at #{audit.chain.broken_at_id}</Pill>)}>
              <div className="max-h-96 overflow-y-auto"><table className="tbl"><thead><tr><th>#</th><th>UTC</th><th>Actor</th><th>Action</th><th>Object</th><th>Outcome</th><th>Hash</th></tr></thead>
                <tbody>{audit?.events.map((e) => <tr key={e.id}><td>{e.id}</td><td className="text-xs">{fmt.utc(e.timestamp_utc)}</td><td>{e.actor}</td><td>{e.action}</td><td className="text-xs">{e.object_type}{e.object_id && ` #${e.object_id}`}</td><td><Pill tone={e.outcome === "success" ? "green" : "red"}>{e.outcome}</Pill></td><td className="mono">{e.event_hash.slice(0, 12)}…</td></tr>)}</tbody></table></div>
            </Card>
          </>
        )}
      </div>
    </Page>
  );
}

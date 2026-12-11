import { Fragment, useMemo, useState } from "react";
import { Card, ErrorBox, JsonView, Note, Page, Pill, Stat } from "../components/ui";
import { download, fmt } from "../lib/api";
import { usePolling } from "../lib/hooks";
import { useAuth } from "../lib/auth";

type Counts = Partial<Record<string, number>>;
interface UserRow {
  id: number; username: string; role: string; is_active: boolean; online: boolean; last_seen_utc: string | null;
  last_login_utc: string | null; last_logout_utc: string | null; last_ip: string | null; last_page: string | null;
  counts_total: Counts; counts_24h: Counts; recent_downloads: { timestamp_utc: string; filename: string | null; bytes: number | null; content_sha256: string | null; module: string }[];
  last_action: { timestamp_utc: string; action: string; module: string; category: string } | null;
}
interface Summary { now_utc: string; online_window_s: number; users: UserRow[]; online: number; events_total: number; events_24h: number }
interface Ev {
  id: number; timestamp_utc: string; username: string; role: string | null; category: string; module: string; action: string;
  method: string; path: string; status: number; duration_ms: number | null; ip: string | null; user_agent: string | null;
  filename: string | null; bytes: number | null; content_sha256: string | null; detail: Record<string, unknown>; event_hash: string;
}

const TABS: [string, string, string][] = [
  ["", "Everything", "slate"], ["page", "Pages opened", "sky"], ["view", "Data viewed", "slate"], ["analyze", "Analyses run", "amber"],
  ["download", "Downloads", "green"], ["upload", "Uploads", "green"], ["modify", "Changes", "amber"],
  ["login,logout", "Sign-ins", "sky"], ["denied", "Denied", "red"],
];
const TONE: Record<string, "slate" | "green" | "red" | "amber" | "sky"> = {
  page: "sky", view: "slate", analyze: "amber", download: "green", upload: "green", modify: "amber", login: "sky", logout: "slate", denied: "red",
};
const RANGES: [string, number | null][] = [["24 h", 24], ["7 days", 168], ["30 days", 720], ["All", null]];
const size = (b: number | null) => (b === null ? "—" : b > 1e6 ? `${(b / 1e6).toFixed(2)} MB` : b > 1e3 ? `${(b / 1e3).toFixed(1)} kB` : `${b} B`);

export default function UserActivity() {
  const { can } = useAuth();
  const isAdmin = can("admin");
  const [sel, setSel] = useState<string>("");
  const [tab, setTab] = useState("");
  const [hours, setHours] = useState<number | null>(168);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<number | null>(null);
  const since = useMemo(() => (hours ? new Date(Date.now() - hours * 3600e3).toISOString() : ""), [hours]);
  const params = new URLSearchParams();
  if (sel) params.set("username", sel);
  if (tab) params.set("category", tab);
  if (since) params.set("since", since.slice(0, 16) + ":00Z");
  if (q) params.set("q", q);
  const qs = params.toString();
  const { data: sum, error: e1 } = usePolling<Summary>(isAdmin ? "/api/admin/activity/summary" : null, 5000);
  const { data: evs, error: e2 } = usePolling<{ total: number; items: Ev[] }>(isAdmin ? `/api/admin/activity?limit=300&${qs}` : null, 5000, [qs]);
  const { data: chain } = usePolling<{ valid: boolean; checked: number; broken_at_id: number | null }>(isAdmin ? "/api/admin/activity/verify" : null, 30000);
  if (!isAdmin) return <Page title="User Activity"><Note tone="warn">Only administrators can review user activity.</Note></Page>;
  const u = sum?.users.find((x) => x.username === sel);
  return (
    <Page title="User Activity" subtitle="What every account opened, viewed, analysed, downloaded, uploaded and changed — live, per user, from the hash-chained activity log."
      actions={<button className="btn" onClick={() => download(`/api/admin/activity/export.csv?${qs}`, `cellguard-activity${sel ? "-" + sel : ""}.csv`)}>Export CSV</button>}>
      <ErrorBox error={e1 || e2} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Online now" value={sum ? `${sum.online} / ${sum.users.length}` : "—"} hint={`active within ${sum?.online_window_s ?? 120} s`} tone={sum?.online ? "good" : "default"} />
        <Stat label="Events (24 h)" value={sum?.events_24h ?? "—"} />
        <Stat label="Events (total)" value={sum?.events_total ?? "—"} />
        <Stat label="Activity chain" value={chain ? (chain.valid ? "valid" : `BROKEN #${chain.broken_at_id}`) : "—"} hint={chain ? `${chain.checked} events verified` : undefined} tone={chain ? (chain.valid ? "good" : "bad") : "default"} />
      </div>
      <Card title="Accounts" className="mt-4" right={<span className="text-xs text-slate-500">auto-refresh 5 s · click a user for their history</span>}>
        <div className="overflow-x-auto"><table className="tbl">
          <thead><tr><th /><th>User</th><th>Role</th><th>Last seen (UTC)</th><th>Last page</th><th>Last action</th><th title="24 h">Pages</th><th title="24 h">Viewed</th><th title="24 h">Analyses</th><th title="24 h">Downloads</th><th title="24 h">Uploads</th><th title="24 h">Changes</th><th title="24 h">Denied</th></tr></thead>
          <tbody>
            <tr className={`cursor-pointer ${sel === "" ? "bg-sky-950/40" : ""}`} onClick={() => setSel("")}><td /><td colSpan={12} className="text-slate-400">All users</td></tr>
            {sum?.users.map((x) => (
              <tr key={x.id} className={`cursor-pointer ${sel === x.username ? "bg-sky-950/40" : ""}`} onClick={() => setSel(x.username)}>
                <td><span title={x.online ? "online" : "offline"} className={`inline-block h-2.5 w-2.5 rounded-full ${x.online ? "bg-emerald-400" : "bg-slate-600"}`} /></td>
                <td>{x.username}{!x.is_active && <span className="ml-1 text-xs text-rose-300">(disabled)</span>}</td>
                <td><Pill>{x.role}</Pill></td>
                <td className="whitespace-nowrap text-xs">{fmt.utc(x.last_seen_utc)}</td>
                <td className="text-xs">{x.last_page ?? "—"}</td>
                <td className="text-xs">{x.last_action ? `${x.last_action.module}: ${x.last_action.action}` : "—"}</td>
                {["page", "view", "analyze", "download", "upload", "modify", "denied"].map((c) => <td key={c} className="text-center">{x.counts_24h[c] ?? 0}</td>)}
              </tr>))}
          </tbody></table></div>
      </Card>
      {u && (
        <div className="mt-4 grid gap-4 xl:grid-cols-2">
          <Card title={`${u.username} · ${u.role}`}>
            <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-sm">
              <span className="text-slate-400">Status</span><span>{u.online ? <Pill tone="green">online</Pill> : <Pill>offline</Pill>}</span>
              <span className="text-slate-400">Last sign-in</span><span>{fmt.utc(u.last_login_utc)}</span>
              <span className="text-slate-400">Last sign-out</span><span>{fmt.utc(u.last_logout_utc)}</span>
              <span className="text-slate-400">Last IP</span><span className="mono">{u.last_ip ?? "—"}</span>
              <span className="text-slate-400">All-time</span><span className="text-xs">{Object.entries(u.counts_total).map(([k, v]) => `${k} ${v}`).join(" · ") || "—"}</span>
            </div>
          </Card>
          <Card title="Recent downloads">
            {u.recent_downloads.length ? <table className="tbl"><thead><tr><th>UTC</th><th>File</th><th>Size</th><th>SHA-256</th></tr></thead>
              <tbody>{u.recent_downloads.map((d, i) => <tr key={i}><td className="whitespace-nowrap text-xs">{fmt.utc(d.timestamp_utc)}</td><td className="text-xs">{d.filename}<div className="text-slate-500">{d.module}</div></td><td className="text-xs">{size(d.bytes)}</td><td className="mono text-[11px]" title={d.content_sha256 ?? ""}>{d.content_sha256?.slice(0, 16) ?? "—"}…</td></tr>)}</tbody></table>
              : <p className="text-sm text-slate-500">No downloads recorded.</p>}
          </Card>
        </div>)}
      <Card title={sel ? `History of ${sel}` : "History of all users"} className="mt-4"
        right={<div className="flex flex-wrap items-center gap-2">
          <select className="input w-28" value={hours ?? ""} onChange={(e) => setHours(e.target.value ? Number(e.target.value) : null)}>{RANGES.map(([l, h]) => <option key={l} value={h ?? ""}>{l}</option>)}</select>
          <input className="input w-48" placeholder="search action, path, file…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>}>
        <div className="mb-3 flex flex-wrap gap-1">
          {TABS.map(([k, l]) => <button key={l} className={`rounded-lg px-2.5 py-1 text-xs ${tab === k ? "bg-sky-800 text-sky-100" : "bg-slate-800 text-slate-300 hover:bg-slate-700"}`} onClick={() => setTab(k)}>{l}</button>)}
          <span className="ml-auto text-xs text-slate-500">{evs ? `${evs.total} events${evs.total > evs.items.length ? ` (showing ${evs.items.length})` : ""}` : ""}</span>
        </div>
        <div className="max-h-[36rem] overflow-y-auto"><table className="tbl">
          <thead><tr><th>UTC</th>{!sel && <th>User</th>}<th>Type</th><th>Module</th><th>Action</th><th>Status</th><th>File</th><th /></tr></thead>
          <tbody>{evs?.items.map((e) => (
            <Fragment key={e.id}>
              <tr>
                <td className="whitespace-nowrap text-xs">{fmt.utc(e.timestamp_utc)}</td>
                {!sel && <td className="text-xs">{e.username}{e.role && <span className="text-slate-500"> · {e.role}</span>}</td>}
                <td><Pill tone={TONE[e.category] ?? "slate"}>{e.category}</Pill></td>
                <td className="text-xs">{e.module}</td>
                <td className="text-xs">{e.action}</td>
                <td className={`text-xs ${e.status >= 400 ? "text-rose-300" : "text-slate-400"}`}>{e.status}</td>
                <td className="text-xs">{e.filename ? <span title={e.content_sha256 ?? ""}>{e.filename} · {size(e.bytes)}</span> : "—"}</td>
                <td><button className="btn-ghost text-xs" onClick={() => setOpen(open === e.id ? null : e.id)}>{open === e.id ? "hide" : "details"}</button></td>
              </tr>
              {open === e.id && <tr><td colSpan={8}><JsonView value={{ path: e.path, method: e.method, ip: e.ip, duration_ms: e.duration_ms, user_agent: e.user_agent, content_sha256: e.content_sha256, detail: e.detail, event_hash: e.event_hash }} /></td></tr>}
            </Fragment>))}
            {evs && !evs.items.length && <tr><td colSpan={8} className="text-slate-500">No activity in this range.</td></tr>}
          </tbody></table></div>
        <p className="mt-2 text-xs text-slate-500">Recorded by the gateway for every signed-in request: secrets (passwords, keys, plaintext) are redacted, dashboard auto-refreshes are not counted. Users are told at sign-in that activity is recorded. Downloads carry the SHA-256 of exactly the bytes sent, so a file found later can be matched to who downloaded it and when.</p>
      </Card>
    </Page>
  );
}

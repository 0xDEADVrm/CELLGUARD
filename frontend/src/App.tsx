import { useEffect, useState, type FormEvent } from "react";
import { NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { pageView } from "./lib/api";
import { useApi } from "./lib/hooks";
import { useAuth } from "./lib/auth";
import Overview from "./pages/Overview";
import TowerMap from "./pages/TowerMap";
import CellInfo from "./pages/CellInfo";
import SignalAnalytics from "./pages/SignalAnalytics";
import FrequencyMonitor from "./pages/FrequencyMonitor";
import RFSimulator from "./pages/RFSimulator";
import Polarization from "./pages/Polarization";
import EncryptionCenter from "./pages/EncryptionCenter";
import SecurityMonitor from "./pages/SecurityMonitor";
import AnomalyDetection from "./pages/AnomalyDetection";
import AttackDefenseLab from "./pages/AttackDefenseLab";
import Forensics from "./pages/Forensics";
import AlertCenter from "./pages/AlertCenter";
import Reports from "./pages/Reports";
import Admin from "./pages/Admin";
import SourceLocalization from "./pages/SourceLocalization";
import LiveMonitor from "./pages/LiveMonitor";
import UserActivity from "./pages/UserActivity";
import FieldValidation from "./pages/FieldValidation";
import NetworkBaselines from "./pages/NetworkBaselines";

const NAV: [string, string, string, boolean?][] = [
  ["/", "Overview", "◉"], ["/live", "Live Monitor", "⦿"], ["/field", "Field Validation", "✓"], ["/baselines", "Network Baselines", "≡"], ["/map", "Cellular Tower Map", "⌖"], ["/cell", "Cell Information", "ⓘ"],
  ["/signal", "Signal Analytics", "∿"], ["/spectrum", "Frequency Monitor", "▤"], ["/rf", "RF Simulator", "≋"],
  ["/polarization", "Polarization Analysis", "⟲"], ["/crypto", "Encryption Center", "🔒"],
  ["/security", "MITM & Security Monitor", "⛨"], ["/anomaly", "AI Anomaly Detection", "✦"],
  ["/localization", "Source Localization", "◎"],
  ["/lab", "Attack & Defense Lab", "⚔"], ["/forensics", "Digital Forensics", "🗂"], ["/alerts", "Alert Center", "⚑"],
  ["/reports", "Reports", "⎙"], ["/admin", "Settings & Admin", "⚙"], ["/activity", "User Activity", "☰", true],
];

function Login() {
  const { login } = useAuth();
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try { await login(u, p); } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="flex min-h-full items-center justify-center p-6">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-4">
        <div className="flex items-center gap-2">
          <img src="/shield.svg" className="h-8 w-8" alt="" />
          <div>
            <div className="text-lg font-bold tracking-wide text-slate-50">CELLGUARD</div>
            <div className="text-xs text-slate-400">Cellular security · signal intelligence · forensics</div>
          </div>
        </div>
        <label className="block"><span className="label">Username</span><input className="input" value={u} onChange={(e) => setU(e.target.value)} autoComplete="username" /></label>
        <label className="block"><span className="label">Password</span><input className="input" type="password" value={p} onChange={(e) => setP(e.target.value)} autoComplete="current-password" /></label>
        {err && <div className="text-sm text-rose-300">{err}</div>}
        <button className="btn w-full justify-center" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        <p className="text-[11px] leading-relaxed text-slate-500">Authorized research, education and defensive use only. Your activity in CELLGUARD (pages opened, analyses, downloads, changes, sign-ins) is recorded and reviewable by administrators.</p>
      </form>
    </div>
  );
}

function PageBeacon() {
  const loc = useLocation();
  useEffect(() => { pageView(loc.pathname); }, [loc.pathname]);
  return null;
}

function DataBanner() {
  const { data } = useApi<{ environments: string[] }>("/api/overview");
  if (!data) return <span />;
  return (
    <div className="hidden text-xs text-slate-500 md:block">
      <span className="mr-2 rounded bg-emerald-950 px-1.5 py-0.5 text-emerald-200">LIVE INSTALL</span>
      {data.environments.join(" · ")}
    </div>
  );
}

export default function App() {
  const { user, ready, logout, can } = useAuth();
  const [open, setOpen] = useState(false);
  if (!ready) return null;
  if (!user) return <Login />;
  return (
    <div className="flex h-full">
      <aside className={`${open ? "block" : "hidden"} fixed inset-y-0 z-[1000] w-64 shrink-0 overflow-y-auto border-r border-slate-800 bg-slate-950 md:static md:block`}>
        <div className="flex items-center gap-2 px-4 py-4">
          <img src="/shield.svg" className="h-7 w-7" alt="" />
          <div><div className="font-bold tracking-wider text-slate-50">CELLGUARD</div><div className="text-[10px] text-slate-500">v2.4.0 · research platform</div></div>
        </div>
        <nav className="space-y-0.5 px-2 pb-4">
          {NAV.filter(([, , , adminOnly]) => !adminOnly || can("admin")).map(([to, label, icon], i) => (
            <NavLink key={to} to={to} end={to === "/"} onClick={() => setOpen(false)}
              className={({ isActive }) => `flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-sm ${isActive ? "bg-sky-900/50 text-sky-200" : "text-slate-300 hover:bg-slate-900"}`}>
              <span className="w-5 text-center text-xs text-slate-500">{i + 1}</span><span className="w-4 text-center">{icon}</span>{label}
            </NavLink>
          ))}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-slate-800 bg-slate-950/80 px-4 py-2">
          <button className="btn-ghost md:hidden" onClick={() => setOpen(!open)}>☰</button>
          <DataBanner />
          <div className="flex items-center gap-3 text-sm">
            <span className="text-slate-400">{user.username} <span className="rounded bg-slate-800 px-1.5 py-0.5 text-xs text-slate-300">{user.role}</span></span>
            <button className="btn-ghost" onClick={logout}>Sign out</button>
          </div>
        </header>
        <main className="min-w-0 flex-1 overflow-y-auto p-4 md:p-6">
          <PageBeacon />
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/map" element={<TowerMap />} />
            <Route path="/cell" element={<CellInfo />} />
            <Route path="/cell/:id" element={<CellInfo />} />
            <Route path="/signal" element={<SignalAnalytics />} />
            <Route path="/spectrum" element={<FrequencyMonitor />} />
            <Route path="/rf" element={<RFSimulator />} />
            <Route path="/polarization" element={<Polarization />} />
            <Route path="/crypto" element={<EncryptionCenter />} />
            <Route path="/security" element={<SecurityMonitor />} />
            <Route path="/anomaly" element={<AnomalyDetection />} />
            <Route path="/localization" element={<SourceLocalization />} />
            <Route path="/lab" element={<AttackDefenseLab />} />
            <Route path="/forensics" element={<Forensics />} />
            <Route path="/alerts" element={<AlertCenter />} />
            <Route path="/reports" element={<Reports />} />
            <Route path="/admin" element={<Admin />} />
            <Route path="/live" element={<LiveMonitor />} />
            <Route path="/activity" element={<UserActivity />} />
            <Route path="/field" element={<FieldValidation />} />
            <Route path="/baselines" element={<NetworkBaselines />} />
            <Route path="*" element={<Navigate to="/" />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

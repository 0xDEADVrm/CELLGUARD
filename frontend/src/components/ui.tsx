import { useEffect, useRef, type ReactNode } from "react";
import Plotly from "plotly.js-dist-min";

export function Page({ title, subtitle, actions, children }: { title: string; subtitle?: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-slate-50">{title}</h1>
          {subtitle && <p className="mt-0.5 max-w-4xl text-sm text-slate-400">{subtitle}</p>}
        </div>
        <div className="flex flex-wrap gap-2">{actions}</div>
      </div>
      {children}
    </div>
  );
}

export function Card({ title, right, children, className = "" }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {(title || right) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-200">{title}</h2>
          <div className="flex items-center gap-2">{right}</div>
        </div>
      )}
      {children}
    </section>
  );
}

export function Stat({ label, value, hint, tone = "default" }: { label: string; value: ReactNode; hint?: ReactNode; tone?: "default" | "good" | "warn" | "bad" }) {
  const c = { default: "text-slate-50", good: "text-emerald-400", warn: "text-amber-400", bad: "text-rose-400" }[tone];
  return (
    <div className="card">
      <div className="text-xs uppercase tracking-wide text-slate-400">{label}</div>
      <div className={`mt-1 text-2xl font-semibold ${c}`}>{value}</div>
      {hint && <div className="mt-0.5 text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

const STATUS_STYLE: Record<string, string> = {
  VERIFIED_SOURCE: "bg-emerald-900/60 text-emerald-300 border-emerald-700",
  DERIVED: "bg-indigo-900/60 text-indigo-300 border-indigo-700",
  ESTIMATED: "bg-amber-900/50 text-amber-300 border-amber-700",
  SIMULATED: "bg-fuchsia-900/40 text-fuchsia-300 border-fuchsia-700",
};
export function DataStatus({ s }: { s: string }) {
  return <span title="Data provenance label" className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold tracking-wide ${STATUS_STYLE[s] ?? "border-slate-600 text-slate-300"}`}>{s.replace("_", " ")}</span>;
}

const SEV: Record<string, string> = {
  critical: "bg-rose-950 text-rose-200 border-rose-600",
  high: "bg-rose-900/60 text-rose-300 border-rose-700",
  medium: "bg-amber-900/50 text-amber-300 border-amber-700",
  low: "bg-sky-900/50 text-sky-300 border-sky-700",
};
export function Severity({ s }: { s: string }) {
  return <span className={`rounded border px-1.5 py-0.5 text-[10px] font-bold uppercase ${SEV[s] ?? ""}`}>{s}</span>;
}

export function Pill({ children, tone = "slate" }: { children: ReactNode; tone?: "slate" | "green" | "red" | "amber" | "sky" }) {
  const c = { slate: "border-slate-600 text-slate-300", green: "border-emerald-700 text-emerald-300 bg-emerald-950/40", red: "border-rose-700 text-rose-300 bg-rose-950/40", amber: "border-amber-700 text-amber-300 bg-amber-950/40", sky: "border-sky-700 text-sky-300 bg-sky-950/40" }[tone];
  return <span className={`rounded-full border px-2 py-0.5 text-[11px] ${c}`}>{children}</span>;
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <div className="animate-pulse py-6 text-center text-sm text-slate-400">{what}…</div>;
}
export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="rounded-lg border border-rose-800 bg-rose-950/50 px-3 py-2 text-sm text-rose-200">⚠ {error}</div>;
}
export function Note({ children, tone = "info" }: { children: ReactNode; tone?: "info" | "warn" }) {
  const c = tone === "warn" ? "border-amber-800 bg-amber-950/40 text-amber-200" : "border-sky-900 bg-sky-950/40 text-sky-200";
  return <div className={`rounded-lg border px-3 py-2 text-xs leading-relaxed ${c}`}>{children}</div>;
}

export function KV({ rows }: { rows: [ReactNode, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(110px,auto)_1fr] gap-x-3 gap-y-1 text-sm">
      {rows.map(([k, v], i) => (
        <div key={i} className="contents">
          <dt className="text-slate-400">{k}</dt>
          <dd className="text-slate-100">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const DARK_LAYOUT = {
  paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)", font: { color: "#cbd5e1", size: 11 },
  margin: { l: 55, r: 15, t: 30, b: 45 },
  xaxis: { gridcolor: "#1e293b", zerolinecolor: "#334155" }, yaxis: { gridcolor: "#1e293b", zerolinecolor: "#334155" },
  legend: { orientation: "h", y: -0.2 },
};

export function Plot({ data, layout = {}, height = 320 }: { data: unknown[]; layout?: Record<string, unknown>; height?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const merged = { ...DARK_LAYOUT, ...layout, height,
      xaxis: { ...DARK_LAYOUT.xaxis, ...(layout.xaxis as object) }, yaxis: { ...DARK_LAYOUT.yaxis, ...(layout.yaxis as object) } };
    Plotly.react(el, data, merged, { responsive: true, displaylogo: false, modeBarButtonsToRemove: ["lasso2d", "select2d"] });
  }, [data, layout, height]);
  useEffect(() => {
    const el = ref.current;
    return () => { if (el) Plotly.purge(el); };
  }, []);
  return <div ref={ref} className="w-full" />;
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="block">
      <span className="label">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-[11px] text-slate-500">{hint}</span>}
    </label>
  );
}

export function NumInput({ value, onChange, step = 1, min, max }: { value: number; onChange: (v: number) => void; step?: number; min?: number; max?: number }) {
  return <input className="input" type="number" value={Number.isFinite(value) ? value : ""} step={step} min={min} max={max} onChange={(e) => onChange(parseFloat(e.target.value))} />;
}

export function JsonView({ value }: { value: unknown }) {
  return <pre className="max-h-80 overflow-auto rounded-lg bg-slate-950 p-2 text-[11px] text-slate-300">{JSON.stringify(value, null, 2)}</pre>;
}

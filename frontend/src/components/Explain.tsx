import { Link } from "react-router-dom";
import { useApi } from "../lib/hooks";
import { fmt } from "../lib/api";
import { ErrorBox, KV, Loading, Note, Pill } from "./ui";

interface Explanation {
  kind: "live_rule" | "ml" | "other"; alert_id: number; detector: string; detector_version: string; score: number | null;
  score_kind: string; score_note: string; disposition: string | null; data_status: string;
  rule?: string; rule_title?: string; description?: string; confidence?: string; confidence_score?: number; confidence_note?: string;
  triggered_rules?: string[]; supporting_measurements?: Record<string, unknown>; baseline?: { key: string; samples: number; confidence: string; frozen: boolean; computed_at: string; note: string } | string | null;
  evidence_refs?: { type: string; id: number; sha256?: string }[]; data_quality_warnings?: string[]; limitations?: string[];
  verification_steps?: string[]; measurement_source?: string; calibration_status?: string; classification_note?: string;
  feature_contributions?: { feature: string; value: number; robust_z: number; baseline_median: number }[];
  model?: { id: number; algorithm: string; version: string; trained_at: string; sha256: string; threshold: number; seed: number } | null;
  explanation?: string;
}

const val = (v: unknown) => (typeof v === "number" ? (Number.isInteger(v) ? String(v) : v.toFixed(2)) : v === null || v === undefined ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v));

/** "Why this alert?": rules, measurements, baseline, model/calibration, data-quality warnings, limitations, verification. */
export function ExplainPanel({ alertId }: { alertId: number }) {
  const { data: x, error, loading } = useApi<Explanation>(`/api/anomaly/explain/${alertId}`, [alertId]);
  if (error) return <ErrorBox error={error} />;
  if (loading || !x) return <Loading what="Loading explanation" />;
  const bl = x.baseline;
  return (
    <div className="space-y-3 text-sm">
      {x.measurement_source === "replay" && <Note tone="warn">Raised from <b>replayed</b> data (a saved recording), not a real-time field measurement.</Note>}
      {x.measurement_source === "simulated" && <Note tone="warn">Raised from <b>synthetic</b> test telemetry.</Note>}
      <KV rows={[
        ["Rule / detector", <span key="r">{x.rule_title ?? x.detector} <span className="mono text-xs text-slate-500">{x.detector} v{x.detector_version}</span></span>],
        ...(x.description ? [["What it checks", x.description] as [string, string]] : []),
        ["Triggered rules", (x.triggered_rules ?? []).length ? <span key="t" className="flex flex-wrap gap-1">{x.triggered_rules!.map((r) => <Pill key={r}>{r}</Pill>)}</span> : "—"],
        ["Confidence", <span key="c">{x.confidence ?? "—"}{x.confidence_score !== undefined && ` (heuristic score ${x.confidence_score.toFixed(2)})`}</span>],
        ["Score", <span key="s">{fmt.num(x.score, 3)} <span className="text-xs text-slate-500">({x.score_kind}) {x.score_note}</span></span>],
        ["Calibration", x.calibration_status ?? "—"],
        ["Analyst verdict", x.disposition ?? "not reviewed yet"],
      ]} />
      {x.confidence_note && <p className="text-xs text-slate-500">{x.confidence_note}</p>}
      {x.supporting_measurements && <div><div className="label">Supporting measurements</div>
        <table className="tbl"><tbody>{Object.entries(x.supporting_measurements).map(([k, v]) => <tr key={k}><td className="mono text-xs text-slate-400">{k}</td><td className="text-xs">{val(v)}</td></tr>)}</tbody></table></div>}
      {x.feature_contributions && <div><div className="label">Feature contributions (largest robust z first)</div>
        <table className="tbl"><thead><tr><th>Feature</th><th>Value</th><th>Baseline median</th><th>Robust z</th></tr></thead>
          <tbody>{x.feature_contributions.map((f) => <tr key={f.feature}><td className="mono text-xs">{f.feature}</td><td>{fmt.num(f.value)}</td><td>{fmt.num(f.baseline_median)}</td><td>{fmt.num(f.robust_z, 1)}</td></tr>)}</tbody></table></div>}
      {x.model && <KV rows={[["Model", `${x.model.algorithm} v${x.model.version} (#${x.model.id}, seed ${x.model.seed})`], ["Model SHA-256", <span key="h" className="mono text-xs">{x.model.sha256?.slice(0, 24)}…</span>], ["Threshold", fmt.num(x.model.threshold, 4)]]} />}
      <div><div className="label">Baseline used</div>
        {bl && typeof bl === "object" ? <div className="text-xs">{bl.key} · {bl.samples} samples · {bl.confidence} confidence{bl.frozen ? " · reviewed (frozen)" : ""} · computed {fmt.utc(bl.computed_at)} <Link className="text-sky-300" to="/baselines">baselines →</Link><div className="text-slate-500">{bl.note}</div></div>
          : <div className="text-xs text-slate-400">{bl ? String(bl) : "This rule compares against the device's own recent history or the reference list, not a stored baseline."}</div>}</div>
      {!!x.data_quality_warnings?.length && <div><div className="label">Data-quality warnings</div><ul className="list-disc pl-5 text-xs text-amber-200">{x.data_quality_warnings.map((w) => <li key={w}>{w}</li>)}</ul></div>}
      {!!x.limitations?.length && <div><div className="label">Why this may be a false positive</div><ul className="list-disc pl-5 text-xs text-slate-300">{x.limitations.map((w) => <li key={w}>{w}</li>)}</ul></div>}
      {!!x.verification_steps?.length && <div><div className="label">How to verify</div><ol className="list-decimal pl-5 text-xs text-slate-300">{x.verification_steps.map((w) => <li key={w}>{w}</li>)}</ol></div>}
      {!!x.evidence_refs?.length && <div><div className="label">Evidence references</div><div className="text-xs">{x.evidence_refs.map((e) => <div key={`${e.type}${e.id}`} className="mono">{e.type} #{e.id}{e.sha256 && ` · sha256 ${e.sha256.slice(0, 16)}…`}</div>)}</div></div>}
      {x.kind === "other" && x.explanation && <p className="text-xs text-slate-300">{x.explanation}</p>}
      <p className="text-[11px] text-slate-500">{x.classification_note ?? "An observation for analyst review, not a confirmed security incident."}</p>
    </div>
  );
}

import { useState } from "react";
import { Card, ErrorBox, JsonView, KV, Note, Page, Pill, Severity } from "../components/ui";
import { api } from "../lib/api";
import { useAction } from "../lib/hooks";
import { useAuth } from "../lib/auth";

interface Finding { detector: string; severity: string; title: string; reason: string; confidence: string; recommended_action: string; category: string; telemetry: Record<string, unknown>; timestamp: string }
interface TlsR { scenario: string; handshake: Record<string, unknown>; findings: Finding[]; certificate: Record<string, string>; trusted_ca_fingerprint: string; alerts_created: number[]; scope: string }

function Findings({ f }: { f: Finding[] }) {
  if (!f.length) return <Pill tone="green">no findings</Pill>;
  return (
    <div className="space-y-2">{f.map((x, i) => (
      <div key={i} className="rounded-lg border border-slate-800 p-2 text-sm">
        <div className="flex flex-wrap items-center gap-2"><Severity s={x.severity} /><b>{x.title}</b><Pill>confidence: {x.confidence}</Pill><span className="text-xs text-slate-500">{x.timestamp}</span></div>
        <div className="mt-1 text-slate-300">{x.reason}</div>
        <div className="mt-1 text-xs text-emerald-300">Recommended: {x.recommended_action}</div>
      </div>))}</div>
  );
}

const SCEN = [["valid", "Legitimate certificate"], ["self_signed", "Self-signed impostor (MITM)"], ["expired", "Expired certificate"], ["wrong_host", "Hostname mismatch"], ["weak_key", "Weak RSA-1024 key"], ["verify_disabled", "Client with verification disabled"]];

export default function SecurityMonitor() {
  const { can } = useAuth();
  const [persist, setPersist] = useState(true);
  const tls = useAction((scenario: string) => api.post<TlsR>("/api/security/tls-handshake", { scenario, persist_alerts: persist }));
  const cfg = useAction(() => api.post<{ findings: Finding[] }>("/api/security/tls-config", { min_version: "TLSv1.0", ciphers: ["TLS_AES_256_GCM_SHA384", "ECDHE-RSA-DES-CBC3-SHA", "RC4-SHA"], verify_peer: true, is_web: true, hsts_max_age: 3600, persist_alerts: persist }));
  const dns = useAction(() => api.post<{ findings: Finding[] }>("/api/security/dns", { known_answers: { "api.cellguard.test": ["192.0.2.10"] }, observations: [{ qname: "api.cellguard.test", answers: ["192.0.2.10"], internal: true }, { qname: "api.cellguard.test", answers: ["203.0.113.66"], internal: true }, { qname: "cdn.example.com", answers: ["10.0.0.5"], internal: false }], persist_alerts: persist }));
  const arp = useAction(() => api.post<{ findings: Finding[] }>("/api/security/arp", { baseline: { "10.10.0.1": "02:00:00:00:00:01", "10.10.0.30": "02:00:00:00:00:30" }, observations: [{ ip: "10.10.0.30", mac: "02:00:00:00:00:30" }, { ip: "10.10.0.1", mac: "02:00:00:00:00:30" }], gateway_ip: "10.10.0.1", persist_alerts: persist }));
  const rt = useAction(() => api.post<{ findings: Finding[] }>("/api/security/routes", { baseline_hops: ["10.10.0.1", "10.20.0.1"], observed_hops: ["10.10.0.1", "10.10.0.30", "10.20.0.1"], persist_alerts: persist }));
  const au = useAction(() => api.post<{ findings: Finding[] }>("/api/security/auth-failures", { events: Array.from({ length: 8 }, (_, i) => ({ t: i * 3, source: "10.10.0.99", outcome: "failure" })), persist_alerts: persist }));
  const r = tls.result;
  return (
    <Page title="MITM & Security Monitor" subtitle="Defensive detection of certificate, TLS, DNS, ARP, routing and authentication anomalies — exercised only inside the isolated lab (127.0.0.1 TLS, RFC 5737/1918 lab addresses, synthetic telemetry)."
      actions={<label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={persist} onChange={(e) => setPersist(e.target.checked)} />Raise alerts in Alert Center</label>}>
      <Note tone="warn">No third-party traffic is intercepted or collected. A single indicator is not proof of an attack; findings carry confidence and a recommended defensive action.</Note>
      <Card title="Live TLS 1.3 handshake lab (loopback)">
        <div className="flex flex-wrap gap-2">{SCEN.map(([k, n]) => <button key={k} disabled={!can("analyst") || tls.busy} className={k === "valid" ? "btn" : "btn-ghost"} onClick={() => tls.run(k)}>{n}</button>)}</div>
        <ErrorBox error={tls.error} />
        {r && (
          <div className="mt-3 grid gap-4 lg:grid-cols-2">
            <div className="space-y-2">
              <div>{r.handshake.established ? <Pill tone={r.scenario === "valid" ? "green" : "red"}>connection established {r.scenario !== "valid" && "— UNSAFE"}</Pill> : <Pill tone="green">connection rejected (fail closed)</Pill>}</div>
              <KV rows={[["Scenario", r.scenario], ["TLS version / cipher", `${r.handshake.tls_version ?? "—"} / ${r.handshake.cipher ?? "—"}`], ["Verifier message", String(r.handshake.verify_message ?? r.handshake.detail ?? "—")], ["Handshake time", `${r.handshake.handshake_ms} ms`],
                ["Presented subject", r.certificate.subject], ["Presented issuer", r.certificate.issuer], ["SHA-256 fingerprint", <span key="f" className="mono">{r.certificate.fingerprint_sha256}</span>], ["Trusted lab CA", <span key="c" className="mono">{r.trusted_ca_fingerprint.slice(0, 32)}…</span>], ["Scope", r.scope]]} />
              {r.alerts_created.length > 0 && <Note>Alerts created: {r.alerts_created.map((a) => `#${a}`).join(", ")}</Note>}
            </div>
            <div><h3 className="label">Detections</h3><Findings f={r.findings} /></div>
          </div>
        )}
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        {([["TLS configuration review", cfg, "Review weak config"], ["DNS anomalies (lab resolver)", dns, "Run DNS check"], ["ARP anomalies (virtual LAN)", arp, "Run ARP check"], ["Unexpected route", rt, "Run route check"], ["Authentication failures", au, "Run auth check"]] as const).map(([t, a, btn]) => (
          <Card key={t} title={t} right={<button className="btn-ghost" disabled={!can("analyst") && t !== "TLS configuration review"} onClick={() => (a.run as () => void)()}>{btn}</button>}>
            <ErrorBox error={a.error} />
            {a.result ? <Findings f={a.result.findings} /> : <p className="text-sm text-slate-500">Uses a built-in lab telemetry sample.</p>}
          </Card>
        ))}
        <Card title="Detector coverage">
          <JsonView value={{ certificates: "RFC 5280 path validation, hostname, expiry, key size ≥ 2048, pin/fingerprint change", tls: "min version, weak suites, verification disabled, HSTS", dns: "known-answer mismatch, private answers for external names, DNSSEC AD flag, answer flapping", arp: "baseline change (gateway = high), one MAC → many IPs", routes: "new intermediate hops", auth: "failure bursts per source (sliding window)", replay: "see Encryption Center + Lab" }} />
        </Card>
      </div>
    </Page>
  );
}

import { useState } from "react";
import { Card, ErrorBox, Field, JsonView, KV, Note, Page, Pill } from "../components/ui";
import { api } from "../lib/api";
import { useAction } from "../lib/hooks";

interface Enc { algorithm: string; key_id: string; nonce: string; ciphertext: string; tag: string; aad: string }
interface Dec { authenticated: boolean; plaintext: string | null; error?: string }
interface HS { established: boolean; algorithm: string; steps: { step: number; actor: string; action: string; detail: Record<string, unknown> }[] }

export default function EncryptionCenter() {
  const [alg, setAlg] = useState("AES-256-GCM");
  const [key, setKey] = useState<{ key_id: string; algorithm: string } | null>(null);
  const [pt, setPt] = useState("Lab telemetry frame #42");
  const [aad, setAad] = useState("hdr:v1;seq=42");
  const [enc, setEnc] = useState<Enc | null>(null);
  const [edit, setEdit] = useState<Enc | null>(null);
  const [dec, setDec] = useState<Dec | null>(null);
  const gen = useAction(async () => { const k = await api.post<{ key_id: string; algorithm: string }>("/api/crypto/keys", { algorithm: alg }); setKey(k); setEnc(null); setDec(null); });
  const doEnc = useAction(async () => { const e = await api.post<Enc>("/api/crypto/encrypt", { key_id: key!.key_id, plaintext: pt, aad: aad }); setEnc(e); setEdit(e); setDec(null); });
  const doDec = useAction(async () => setDec(await api.post<Dec>("/api/crypto/decrypt", { key_id: key!.key_id, nonce: edit!.nonce, ciphertext: edit!.ciphertext, tag: edit!.tag, aad: edit!.aad })));
  const flip = (field: "ciphertext" | "tag" | "nonce" | "aad") => {
    if (!edit) return;
    const v = edit[field] || "00";
    const b = (parseInt(v.slice(0, 2), 16) ^ 0x01).toString(16).padStart(2, "0");
    setEdit({ ...edit, [field]: b + v.slice(2) });
    setDec(null);
  };
  const hs = useAction((mitm: boolean, tamper: boolean) => api.post<HS>("/api/crypto/handshake", { algorithm: alg, mitm, tamper_signature: tamper }));
  const rp = useAction(() => api.post<{ results: { seq: number; accepted: boolean; reason: string }[] }>("/api/crypto/replay-test", { sequence: [1, 2, 3, 3, 5, 4, 70, 4, 6, 71, 70] }));
  const sv = useAction((tamper: boolean) => api.post<{ signature: string; valid: boolean; verified_message: string }>("/api/crypto/sign-verify", { message: pt, tamper }));
  const kat = useAction(() => api.get<{ checks: { check: string; passed: boolean }[] }>("/api/crypto/self-test"));

  return (
    <Page title="Encryption Center" subtitle="Authenticated encryption (AES-256-GCM, ChaCha20-Poly1305), X25519 + HKDF-SHA-256 key agreement, Ed25519 signatures and replay protection — using the vetted `cryptography` library only."
      actions={<button className="btn-ghost" onClick={() => kat.run()}>Run known-answer self-test</button>}>
      {kat.result && <Card title="Self-test (published test vectors + negative tests)"><div className="flex flex-wrap gap-2">{kat.result.checks.map((c) => <Pill key={c.check} tone={c.passed ? "green" : "red"}>{c.passed ? "✓" : "✗"} {c.check}</Pill>)}</div></Card>}
      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="1 · Sender: encrypt + authenticate">
          <div className="grid grid-cols-2 gap-2">
            <Field label="Algorithm"><select className="input" value={alg} onChange={(e) => setAlg(e.target.value)}><option>AES-256-GCM</option><option>ChaCha20-Poly1305</option></select></Field>
            <div className="flex items-end"><button className="btn" onClick={() => gen.run()}>Generate 256-bit key</button></div>
          </div>
          {key && <div className="mt-2 text-sm">Key identifier: <span className="mono text-sky-300">{key.key_id}</span> <span className="text-xs text-slate-500">(key bytes never leave the server)</span></div>}
          <div className="mt-3 space-y-2">
            <Field label="Plaintext (test data only)"><input className="input" value={pt} onChange={(e) => setPt(e.target.value)} /></Field>
            <Field label="Associated data (authenticated, not encrypted)"><input className="input" value={aad} onChange={(e) => setAad(e.target.value)} /></Field>
            <button className="btn" disabled={!key} onClick={() => doEnc.run()}>Encrypt</button>
          </div>
          {enc && <div className="mt-3"><KV rows={[["Algorithm", enc.algorithm], ["Key ID", <span key="k" className="mono">{enc.key_id}</span>], ["Nonce (96-bit)", <span key="n" className="mono">{enc.nonce}</span>], ["Ciphertext", <span key="c" className="mono">{enc.ciphertext}</span>], ["Tag (128-bit)", <span key="t" className="mono">{enc.tag}</span>]]} /></div>}
          <ErrorBox error={doEnc.error || gen.error} />
        </Card>
        <Card title="2 · Channel → Receiver: verify + decrypt (tamper test)">
          {!edit ? <p className="text-sm text-slate-400">Encrypt a message first.</p> : (
            <>
              <div className="space-y-2">
                {(["nonce", "ciphertext", "tag", "aad"] as const).map((f) => (
                  <div key={f} className="flex items-center gap-2"><span className="w-20 text-xs text-slate-400">{f}</span><input className={`input mono ${enc && edit[f] !== enc[f] ? "border-rose-600" : ""}`} value={edit[f]} onChange={(e) => setEdit({ ...edit, [f]: e.target.value })} /><button className="btn-ghost whitespace-nowrap" onClick={() => flip(f)}>flip bit</button></div>
                ))}
              </div>
              <div className="mt-3 flex gap-2"><button className="btn" onClick={() => doDec.run()}>Verify & decrypt</button><button className="btn-ghost" onClick={() => { setEdit(enc); setDec(null); }}>Reset to original</button></div>
              {dec && (dec.authenticated
                ? <div className="mt-3 rounded-lg border border-emerald-700 bg-emerald-950/40 p-3 text-sm">✓ Tag verified. Plaintext released: <b>{dec.plaintext}</b></div>
                : <div className="mt-3 rounded-lg border border-rose-700 bg-rose-950/40 p-3 text-sm">✗ {dec.error}. <b>No plaintext released</b> (fail closed).</div>)}
            </>
          )}
        </Card>
      </div>
      <Card title="3 · Authenticated key exchange (X25519 + HKDF-SHA-256 + Ed25519 transcript signature)"
        right={<><button className="btn" onClick={() => hs.run(false, false)}>Run handshake</button><button className="btn-danger" onClick={() => hs.run(true, false)}>Run with MITM key substitution</button><button className="btn-ghost" onClick={() => hs.run(false, true)}>Tamper signature</button></>}>
        {hs.result && (
          <div>
            <div className="mb-2">{hs.result.established ? <Pill tone="green">session established</Pill> : <Pill tone="red">handshake aborted — fail closed</Pill>}</div>
            <ol className="space-y-2">{hs.result.steps.map((s) => (
              <li key={s.step} className={`rounded-lg border p-2 text-sm ${s.actor.includes("attacker") ? "border-rose-700 bg-rose-950/30" : "border-slate-800"}`}>
                <div><b className="text-sky-300">{s.step}. {s.actor}</b> — {s.action}</div>
                <div className="mono mt-1 text-slate-400">{Object.entries(s.detail).map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(" · ")}</div>
              </li>))}</ol>
          </div>
        )}
        <div className="mt-2"><Note>Teaching protocol that mirrors the shape of TLS 1.3 (ephemeral ECDHE, transcript-bound HKDF, signed transcript). Production traffic must use real TLS 1.3 — see the Security Monitor's loopback TLS lab.</Note></div>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="4 · Replay protection (sliding window)" right={<button className="btn" onClick={() => rp.run()}>Run sequence</button>}>
          {rp.result && <table className="tbl"><thead><tr><th>seq</th><th>result</th><th>reason</th></tr></thead><tbody>{rp.result.results.map((r, i) => <tr key={i}><td>{r.seq}</td><td>{r.accepted ? <Pill tone="green">accept</Pill> : <Pill tone="red">reject</Pill>}</td><td className="text-xs">{r.reason}</td></tr>)}</tbody></table>}
        </Card>
        <Card title="5 · Digital signature (Ed25519)" right={<><button className="btn" onClick={() => sv.run(false)}>Sign & verify</button><button className="btn-ghost" onClick={() => sv.run(true)}>Verify modified message</button></>}>
          {sv.result && <KV rows={[["Signature", <span key="s" className="mono">{sv.result.signature}</span>], ["Verified message", sv.result.verified_message], ["Valid", sv.result.valid ? <Pill key="v" tone="green">valid</Pill> : <Pill key="v" tone="red">INVALID</Pill>]]} />}
        </Card>
      </div>
      <Card title="Key-management rules enforced"><JsonView value={{ key_generation: "OS CSPRNG via library generate_key()", key_exposure: "only a truncated SHA-256 key identifier is ever returned", nonce: "32-bit random prefix + 64-bit counter per key; never reused; hard stop at 2^32 invocations", key_lifetime: "in-memory, 1 h TTL; rotate on exhaustion", logging: "keys, plaintext secrets and passwords are never logged", custom_crypto: "none — standard algorithms from the maintained `cryptography` library" }} /></Card>
    </Page>
  );
}

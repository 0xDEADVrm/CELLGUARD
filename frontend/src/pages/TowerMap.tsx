import { useEffect, useMemo, useState } from "react";
import { Circle, CircleMarker, MapContainer, Polygon, Polyline, Rectangle, TileLayer, Tooltip, useMap } from "react-leaflet";
import { Link } from "react-router-dom";
import { Card, DataStatus, ErrorBox, KV, Loading, Note, Page, Pill } from "../components/ui";
import { api, fmt } from "../lib/api";
import { useApi } from "../lib/hooks";

export interface Site {
  id: number; site_label: string; latitude: number; longitude: number; coord_precision_m: number; height_m: number;
  data_status: string; observed_at: string; rats: string[]; cell_count?: number;
  source: { name: string; type: string; trust_level: string; license: string };
}
export interface CellT {
  id: number; rat: string; plmn: string; mcc: string; mnc: string; lac_tac: number; area_code_kind: string; cell_identity: number;
  identity_kind: string; node_id: number | null; local_cell_id: number | null; pci: number | null; pci_kind: string; band: string;
  arfcn: number | null; channel_kind: string; dl_freq_mhz: number | null; bandwidth_mhz: number | null; azimuth_deg: number | null;
  tx_power_dbm: number | null; data_status: string; last_updated: string;
}
interface SiteDetail extends Site { cells: CellT[]; nearby_sites: { id: number; site_label: string; distance_m: number; bearing_deg: number; latitude: number; longitude: number; data_status: string }[]; notes: string[] }

interface LPt { lat: number; lon: number }
interface FieldMap {
  window: { since: string; until: string }; denied_layers: string[]; legend: Record<string, string>;
  reference_cells?: (LPt & { cell_id: number; precision_m: number; rat: string; plmn: string; cell_identity: number; pci: number | null; data_status: string })[];
  reference_clusters?: (LPt & { count: number })[];
  live_cells?: (LPt & { cell_id: number; precision_m: number; rat: string; plmn: string; cell_identity: number; pci: number | null; data_status: string })[];
  sensors?: (LPt & { device: string; accuracy_m: number | null; at: string; location_source: string | null; measurement_source: string })[];
  gps_points?: (LPt & { accuracy_m: number | null; rsrp: number | null; rat: string; cell_identity: number | null; at: string; measurement_source: string })[];
  paths?: { device_id: number; device: string; points: [number, number][] }[];
  heatmap?: (LPt & { rsrp_median: number; n: number })[]; heatmap_grid_m?: number;
  sdr_sensors?: (LPt & { device: string; precision_m: number | null })[];
  localization?: (LPt & { alert_id?: number; run_id?: number; semi_major_95_m?: number | null; ellipse_latlon?: [number, number][] | null; quality: string | null; data_status: string; source: string })[];
  alerts?: (LPt & { alert_id: number; severity: string; title: string; rule: string })[];
}
const LAYERS: [string, string][] = [["reference_cells", "Reference towers"], ["live_cells", "Live-estimated cells"], ["sensors", "Phone positions"],
  ["gps_points", "GPS fixes + accuracy"], ["paths", "Movement paths"], ["heatmap", "RSRP heatmap"], ["sdr_sensors", "SDR sensors"],
  ["localization", "Localization ellipses"], ["alerts", "Alert overlay"]];
const SEV_COLOR: Record<string, string> = { critical: "#f43f5e", high: "#fb923c", medium: "#facc15", low: "#94a3b8" };

const RAT_COLOR: Record<string, string> = { "5G": "#a78bfa", "4G": "#38bdf8", "3G": "#34d399", "2G": "#fbbf24" };
const TILE = import.meta.env.VITE_TILE_URL ?? "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";

function FitBounds({ pts }: { pts: [number, number][] }) {
  const map = useMap();
  useEffect(() => {
    if (pts.length) map.fitBounds(pts, { padding: [30, 30], maxZoom: 16 });
  }, [pts.length]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

export default function TowerMap() {
  const [rat, setRat] = useState("");
  const [status, setStatus] = useState("");
  const [band, setBand] = useState("");
  const q = new URLSearchParams({ ...(rat && { rat }), ...(status && { status }), ...(band && { band }) }).toString();
  const { data: sites, error } = useApi<Site[]>(`/api/network/sites?${q}`, [q]);
  const [sel, setSel] = useState<SiteDetail | null>(null);
  const [heat, setHeat] = useState<{ lats: number[]; lons: number[]; rsrp_dbm: number[][]; assumptions: string; warnings: string[] } | null>(null);
  const [heatCell, setHeatCell] = useState<number | null>(null);

  const open = async (id: number) => { setHeat(null); setHeatCell(null); setSel(await api.get<SiteDetail>(`/api/network/sites/${id}`)); };
  const showCoverage = async (cellId: number) => {
    setHeatCell(cellId);
    setHeat(await api.get(`/api/rf/coverage/${cellId}?radius_km=2.5&n=41`));
  };
  const heatRects = useMemo(() => {
    if (!heat) return [];
    const out: { b: [[number, number], [number, number]]; v: number }[] = [];
    const dl = (heat.lats[1] - heat.lats[0]) / 2, dn = (heat.lons[1] - heat.lons[0]) / 2;
    heat.lats.forEach((la, i) => heat.lons.forEach((lo, j) => {
      const v = heat.rsrp_dbm[i][j];
      if (v > -125) out.push({ b: [[la - dl, lo - dn], [la + dl, lo + dn]], v });
    }));
    return out;
  }, [heat]);
  const [layers, setLayers] = useState<string[]>(["live_cells", "sensors", "heatmap", "localization", "alerts"]);
  const [hours, setHours] = useState(24);
  const fq = `/api/field/map?hours=${hours}&layers=${layers.join(",") || "none"}`;
  const fm = useApi<FieldMap>(fq, [fq]);
  const f = fm.data;
  const toggle = (k: string) => setLayers((l) => (l.includes(k) ? l.filter((x) => x !== k) : [...l, k]));
  const allPts = useMemo(() => [...(sites ?? []).map((x) => [x.latitude, x.longitude]), ...(f?.sensors ?? []).map((x) => [x.lat, x.lon]), ...(f?.live_cells ?? []).map((x) => [x.lat, x.lon])], [sites, f]);
  const color = (v: number) => (v > -80 ? "#22c55e" : v > -90 ? "#84cc16" : v > -100 ? "#eab308" : v > -110 ? "#f97316" : "#ef4444");

  return (
    <Page title="Cellular Tower Map" subtitle="Reference towers, cells estimated from your own phones, phone GPS fixes, SDR sensors and transmitter estimates, each labelled with its data status. It is not a subscriber locator: selecting a site shows only fields present in the dataset.">
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <label><span className="label">Technology</span><select className="input" value={rat} onChange={(e) => setRat(e.target.value)}><option value="">All</option>{["2G", "3G", "4G", "5G"].map((r) => <option key={r}>{r}</option>)}</select></label>
          <label><span className="label">Band</span><select className="input" value={band} onChange={(e) => setBand(e.target.value)}><option value="">All</option>{["GSM900", "B1", "B3", "B40", "n78"].map((r) => <option key={r}>{r}</option>)}</select></label>
          <label><span className="label">Data status</span><select className="input" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option>{["VERIFIED_SOURCE", "DERIVED", "ESTIMATED", "SIMULATED"].map((r) => <option key={r}>{r}</option>)}</select></label>
          <div className="flex gap-2 text-xs">{Object.entries(RAT_COLOR).map(([k, c]) => <span key={k} className="flex items-center gap-1"><span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: c }} />{k}</span>)}<span className="ml-2 flex items-center gap-1"><span className="inline-block h-2.5 w-2.5 rounded-full border-2 border-dashed border-amber-400" />estimated location (radius = precision)</span></div>
        </div>
      </Card>
      <Card title="Field layers" className="mt-3" right={<select className="input w-32" value={hours} onChange={(e) => setHours(Number(e.target.value))}>{[1, 6, 24, 72, 168, 720].map((h) => <option key={h} value={h}>last {h < 48 ? `${h} h` : `${h / 24} d`}</option>)}</select>}>
        <div className="flex flex-wrap gap-3 text-xs">{LAYERS.map(([k, l]) => <label key={k} className="flex items-center gap-1" title={f?.legend[k]}>
          <input type="checkbox" checked={layers.includes(k)} onChange={() => toggle(k)} />{l}{f?.denied_layers.includes(k) && <span className="text-amber-300">(investigator+)</span>}</label>)}</div>
        <div className="mt-2 grid gap-1 text-[11px] text-slate-400 md:grid-cols-2">
          <span><span className="inline-block h-2.5 w-2.5 rounded-full bg-pink-500" /> phone GPS position — MEASURED by the phone (circle = its accuracy)</span>
          <span><span className="inline-block h-2.5 w-2.5 rounded-full border border-dashed border-amber-400" /> live cell — ESTIMATED from your readings; a phone cannot measure where a tower stands</span>
          <span><span className="inline-block h-2.5 w-2.5 rounded-full border border-slate-200 bg-slate-600" /> reference tower — as published by the source (VERIFIED_SOURCE / ESTIMATED)</span>
          <span><span className="inline-block h-2.5 w-2.5 rounded-full bg-cyan-700" /> SDR sensor — surveyed position · <span className="text-rose-400">red</span>/<span className="text-violet-400">violet</span> ellipse = live / SIMULATED transmitter estimate (95 %)</span>
          <span>heatmap = median serving RSRP of your own reports per {f?.heatmap_grid_m ?? 150} m square · rings = live alerts (for review)</span>
          {f && <span>window {fmt.utc(f.window.since)} → {fmt.utc(f.window.until)} · {f.sensors?.length ?? 0} phones · {f.live_cells?.length ?? 0} live cells · {f.gps_points?.length ?? 0} fixes</span>}
        </div>
        <ErrorBox error={fm.error} />
      </Card>
      <ErrorBox error={error} />
      <div className="grid gap-4 xl:grid-cols-[1fr_420px]">
        <div className="card h-[620px] p-0">
          {!sites ? <Loading /> : (
            <MapContainer center={[12.97, 77.59]} zoom={13} className="h-full w-full rounded-xl">
              <TileLayer url={TILE} attribution="&copy; OpenStreetMap contributors" />
              <FitBounds pts={allPts as [number, number][]} />
              {f?.heatmap?.map((h, i) => { const d = (f.heatmap_grid_m ?? 150) / 2 / 111_000, dl = d / Math.cos((h.lat * Math.PI) / 180);
                return <Rectangle key={`h${i}`} bounds={[[h.lat - d, h.lon - dl], [h.lat + d, h.lon + dl]]} pathOptions={{ stroke: false, fillColor: color(h.rsrp_median), fillOpacity: 0.45 }}><Tooltip>median RSRP {h.rsrp_median} dBm (n={h.n}) · MEASURED</Tooltip></Rectangle>; })}
              {f?.paths?.map((p) => <Polyline key={`p${p.device_id}`} positions={p.points} pathOptions={{ color: "#f472b6", weight: 2 }}><Tooltip>path of {p.device}</Tooltip></Polyline>)}
              {f?.gps_points?.map((g, i) => <Circle key={`g${i}`} center={[g.lat, g.lon]} radius={g.accuracy_m ?? 5} pathOptions={{ color: g.measurement_source === "replay" ? "#a78bfa" : "#f472b6", weight: 1, fillOpacity: 0.1 }}><Tooltip>{fmt.utc(g.at)} · RSRP {g.rsrp ?? "—"} · ±{g.accuracy_m ?? "?"} m GPS{g.measurement_source === "replay" ? " · REPLAY" : ""}</Tooltip></Circle>)}
              {f?.live_cells?.map((c) => <Circle key={`lc${c.cell_id}`} center={[c.lat, c.lon]} radius={Math.min(c.precision_m, 5000)} pathOptions={{ color: "#fbbf24", dashArray: "4 4", weight: 1, fillOpacity: 0.05 }}>
                <Tooltip>{c.rat} {c.plmn} cell {c.cell_identity} · ESTIMATED ±{Math.round(c.precision_m)} m (from your readings, not the real tower position)</Tooltip></Circle>)}
              {f?.reference_clusters?.map((c, i) => <CircleMarker key={`rc${i}`} center={[c.lat, c.lon]} radius={6 + Math.log2(c.count)} pathOptions={{ color: "#e2e8f0", fillColor: "#475569", fillOpacity: 0.8 }}><Tooltip>{c.count} reference towers</Tooltip></CircleMarker>)}
              {f?.reference_cells?.map((c) => <CircleMarker key={`r${c.cell_id}`} center={[c.lat, c.lon]} radius={4} pathOptions={{ color: c.data_status === "ESTIMATED" ? "#fbbf24" : "#e2e8f0", weight: 1, fillColor: RAT_COLOR[c.rat] ?? "#94a3b8", fillOpacity: 0.7 }}><Tooltip>{c.rat} {c.plmn} {c.cell_identity} · reference ({c.data_status}, ±{Math.round(c.precision_m)} m)</Tooltip></CircleMarker>)}
              {f?.sdr_sensors?.map((d, i) => <CircleMarker key={`sd${i}`} center={[d.lat, d.lon]} radius={7} pathOptions={{ color: "#22d3ee", fillColor: "#0e7490", fillOpacity: 0.9 }}><Tooltip>SDR sensor {d.device} (surveyed ±{d.precision_m ?? "?"} m)</Tooltip></CircleMarker>)}
              {f?.localization?.map((l, i) => l.ellipse_latlon?.length ? <Polygon key={`l${i}`} positions={l.ellipse_latlon} pathOptions={{ color: l.data_status === "SIMULATED" ? "#a78bfa" : "#ef4444", weight: 2, fillOpacity: 0.08 }}><Tooltip>{l.source} · {l.data_status} · 95 % ellipse · quality {l.quality ?? "—"}</Tooltip></Polygon>
                : l.semi_major_95_m ? <Circle key={`l${i}`} center={[l.lat, l.lon]} radius={l.semi_major_95_m} pathOptions={{ color: "#ef4444", weight: 2, fillOpacity: 0.05 }}><Tooltip>{l.source} · {l.data_status} · 95 % semi-major</Tooltip></Circle> : null)}
              {f?.sensors?.map((d, i) => <CircleMarker key={`s${i}`} center={[d.lat, d.lon]} radius={8} pathOptions={{ color: "#fff", weight: 2, fillColor: "#ec4899", fillOpacity: 1 }}><Tooltip>{d.device} · {fmt.utc(d.at)} · GPS ±{d.accuracy_m ?? "?"} m ({d.location_source ?? "?"}) · MEASURED</Tooltip></CircleMarker>)}
              {f?.alerts?.map((a) => <CircleMarker key={`a${a.alert_id}`} center={[a.lat, a.lon]} radius={5} pathOptions={{ color: SEV_COLOR[a.severity] ?? "#94a3b8", weight: 3, fill: false }}><Tooltip>#{a.alert_id} {a.title} ({a.severity}, for review)</Tooltip></CircleMarker>)}
              {heatRects.map((r, i) => <Rectangle key={i} bounds={r.b} pathOptions={{ stroke: false, fillColor: color(r.v), fillOpacity: 0.35 }} />)}
              {sel?.nearby_sites.map((n) => <Polyline key={n.id} positions={[[sel.latitude, sel.longitude], [n.latitude, n.longitude]]} pathOptions={{ color: "#64748b", weight: 1, dashArray: "4 4" }} />)}
              {sites.map((s) => (
                <CircleMarker key={s.id} center={[s.latitude, s.longitude]} radius={s.id === sel?.id ? 11 : 7}
                  pathOptions={{ color: s.data_status === "ESTIMATED" ? "#fbbf24" : "#e2e8f0", dashArray: s.data_status === "ESTIMATED" ? "3 3" : undefined, weight: 2, fillColor: RAT_COLOR[s.rats.includes("5G") ? "5G" : s.rats.includes("4G") ? "4G" : s.rats[0]] ?? "#94a3b8", fillOpacity: 0.9 }}
                  eventHandlers={{ click: () => open(s.id) }}>
                  <Tooltip>{s.site_label} · {s.rats.join("/")} · {s.data_status}</Tooltip>
                </CircleMarker>
              ))}
            </MapContainer>
          )}
        </div>
        <div className="space-y-3">
          {!sel ? <Card title="Site details"><p className="text-sm text-slate-400">Select a marker to view its metadata, provenance and neighbouring sites.</p>{sites && <p className="mt-2 text-xs text-slate-500">{sites.length} sites shown.</p>}</Card> : (
            <>
              <Card title={sel.site_label} right={<DataStatus s={sel.data_status} />}>
                <KV rows={[
                  ["Coordinates", `${sel.latitude.toFixed(6)}, ${sel.longitude.toFixed(6)} (WGS-84)`],
                  ["Precision", `± ${sel.coord_precision_m} m`],
                  ["Antenna height", `${sel.height_m} m`],
                  ["Source", <span key="s">{sel.source.name} <Pill>{sel.source.type}</Pill></span>],
                  ["Trust / licence", `${sel.source.trust_level} · ${sel.source.license}`],
                  ["Observed (UTC)", fmt.utc(sel.observed_at)],
                ]} />
                {heat && <Note>Coverage overlay for cell #{heatCell}: predicted median RSRP. {heat.assumptions}. {heat.warnings.join("; ")}</Note>}
              </Card>
              <Card title={`Cells (${sel.cells.length})`}>
                <div className="max-h-72 overflow-y-auto">
                  <table className="tbl">
                    <thead><tr><th>RAT</th><th>Band</th><th>PCI</th><th>Identity</th><th>Az</th><th /></tr></thead>
                    <tbody>{sel.cells.map((c) => (
                      <tr key={c.id}>
                        <td><span style={{ color: RAT_COLOR[c.rat] }}>{c.rat}</span></td><td>{c.band}</td><td>{c.pci}</td>
                        <td className="mono">{c.cell_identity}</td><td>{c.azimuth_deg}°</td>
                        <td className="whitespace-nowrap"><Link className="text-xs text-sky-400" to={`/cell/${c.id}`}>info</Link>{c.dl_freq_mhz && <button className="ml-2 text-xs text-emerald-400" onClick={() => showCoverage(c.id)}>coverage</button>}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              </Card>
              <Card title="Nearby sites (≤ 3 km)">
                <table className="tbl"><tbody>{sel.nearby_sites.map((n) => (
                  <tr key={n.id} className="cursor-pointer hover:bg-slate-800/40" onClick={() => open(n.id)}><td>{n.site_label}</td><td>{(n.distance_m / 1000).toFixed(2)} km</td><td>{n.bearing_deg}°</td><td><DataStatus s={n.data_status} /></td></tr>
                ))}</tbody></table>
              </Card>
              {sel.notes.map((n, i) => <Note key={i}>{n}</Note>)}
            </>
          )}
        </div>
      </div>
    </Page>
  );
}

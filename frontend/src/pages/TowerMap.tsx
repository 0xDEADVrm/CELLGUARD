import { useEffect, useMemo, useState } from "react";
import { CircleMarker, MapContainer, Polyline, Rectangle, TileLayer, Tooltip, useMap } from "react-leaflet";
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

const RAT_COLOR: Record<string, string> = { "5G": "#a78bfa", "4G": "#38bdf8", "3G": "#34d399", "2G": "#fbbf24" };
const TILE = import.meta.env.VITE_TILE_URL ?? "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";

function FitBounds({ sites }: { sites: Site[] }) {
  const map = useMap();
  useEffect(() => {
    if (sites.length) map.fitBounds(sites.map((s) => [s.latitude, s.longitude]) as [number, number][], { padding: [30, 30] });
  }, [sites.length]); // eslint-disable-line react-hooks/exhaustive-deps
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
  const color = (v: number) => (v > -80 ? "#22c55e" : v > -90 ? "#84cc16" : v > -100 ? "#eab308" : v > -110 ? "#f97316" : "#ef4444");

  return (
    <Page title="Cellular Tower Map" subtitle="Geospatial metadata viewer for authorized / synthetic sites. It is not a subscriber locator: selecting a site shows only fields present in the dataset.">
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <label><span className="label">Technology</span><select className="input" value={rat} onChange={(e) => setRat(e.target.value)}><option value="">All</option>{["2G", "3G", "4G", "5G"].map((r) => <option key={r}>{r}</option>)}</select></label>
          <label><span className="label">Band</span><select className="input" value={band} onChange={(e) => setBand(e.target.value)}><option value="">All</option>{["GSM900", "B1", "B3", "B40", "n78"].map((r) => <option key={r}>{r}</option>)}</select></label>
          <label><span className="label">Data status</span><select className="input" value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option>{["VERIFIED_SOURCE", "DERIVED", "ESTIMATED", "SIMULATED"].map((r) => <option key={r}>{r}</option>)}</select></label>
          <div className="flex gap-2 text-xs">{Object.entries(RAT_COLOR).map(([k, c]) => <span key={k} className="flex items-center gap-1"><span className="inline-block h-2.5 w-2.5 rounded-full" style={{ background: c }} />{k}</span>)}<span className="ml-2 flex items-center gap-1"><span className="inline-block h-2.5 w-2.5 rounded-full border-2 border-dashed border-amber-400" />estimated location (radius = precision)</span></div>
        </div>
      </Card>
      <ErrorBox error={error} />
      <div className="grid gap-4 xl:grid-cols-[1fr_420px]">
        <div className="card h-[620px] p-0">
          {!sites ? <Loading /> : (
            <MapContainer center={[12.97, 77.59]} zoom={13} className="h-full w-full rounded-xl">
              <TileLayer url={TILE} attribution="&copy; OpenStreetMap contributors" />
              <FitBounds sites={sites} />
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

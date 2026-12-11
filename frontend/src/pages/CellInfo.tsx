import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { Card, DataStatus, ErrorBox, KV, Loading, Note, Page } from "../components/ui";
import { fmt } from "../lib/api";
import { useApi } from "../lib/hooks";
import type { CellT, Site } from "./TowerMap";

interface CellDetail extends CellT { site: Site; pci_reuse: { cell_id: number; site_label: string; cell_identity: number; distance_m: number }[]; notes: string[] }

function decodeIdentity(c: CellT) {
  if (c.rat === "4G") return `eNB ID ${Math.floor(c.cell_identity / 256)} · local cell ID ${c.cell_identity % 256} (ECI = eNB·256 + cell)`;
  if (c.rat === "5G") return `NR cell identity (36-bit). The gNB ID length is set by the operator (22–32 bits), so the split is not unique; e.g. with a 24-bit gNB ID: gNB ${Math.floor(c.cell_identity / 4096)} · local cell ${c.cell_identity % 4096}`;
  return "Technology-specific identifier";
}

export default function CellInfo() {
  const { id } = useParams();
  const nav = useNavigate();
  const { data: cells } = useApi<{ id: number; label: string }[]>("/api/signal/cells");
  const [cid, setCid] = useState<string | undefined>(id);
  useEffect(() => { if (!cid && cells?.length) setCid(String(cells[0].id)); }, [cells, cid]);
  useEffect(() => { if (id) setCid(id); }, [id]);
  const { data: c, error } = useApi<CellDetail>(cid ? `/api/network/cells/${cid}` : null, [cid]);
  return (
    <Page title="Cell Information" subtitle="Identifier semantics, radio parameters and provenance for a single cell."
      actions={<select className="input w-80" value={cid ?? ""} onChange={(e) => nav(`/cell/${e.target.value}`)}>{cells?.map((x) => <option key={x.id} value={x.id}>{x.label}</option>)}</select>}>
      <ErrorBox error={error} />
      {!c ? <Loading /> : (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Identity" right={<DataStatus s={c.data_status} />}>
            <KV rows={[
              ["PLMN (MCC-MNC)", <span key="p">{c.plmn}{(c.mcc === "001" || c.mcc === "999") && <span className="text-xs text-slate-500"> (3GPP test network code — not a real operator)</span>}</span>],
              [c.area_code_kind, c.lac_tac],
              [c.identity_kind, <span key="i" className="mono">{c.cell_identity}</span>],
              ["Decoded", decodeIdentity(c)],
              [c.pci_kind, c.pci ?? "—"],
              ["Global cell id", <span key="g" className="mono">{c.plmn}-{c.cell_identity}</span>],
            ]} />
          </Card>
          <Card title="Radio parameters">
            <KV rows={[
              ["Technology", c.rat], ["Band", c.band], [c.channel_kind, c.arfcn ?? "—"],
              ["DL centre frequency", c.dl_freq_mhz ? `${c.dl_freq_mhz} MHz` : "—"],
              ["Channel bandwidth", c.bandwidth_mhz ? `${c.bandwidth_mhz} MHz` : "—"],
              ["Sector azimuth", c.azimuth_deg !== null ? `${c.azimuth_deg}° (true north)` : "—"],
              ["Total Tx power", c.tx_power_dbm ? `${c.tx_power_dbm} dBm` : "—"],
              ["Last updated (UTC)", fmt.utc(c.last_updated)],
            ]} />
          </Card>
          <Card title="Site & provenance">
            <KV rows={[["Site", c.site.site_label], ["Location", `${c.site.latitude}, ${c.site.longitude} ± ${c.site.coord_precision_m} m`],
              ["Site status", <DataStatus key="d" s={c.site.data_status} />], ["Source", c.site.source.name], ["Licence/authority", c.site.source.license]]} />
            <div className="mt-3 flex gap-2"><Link className="btn-ghost" to="/map">Show on map</Link><Link className="btn-ghost" to="/signal">Signal analytics</Link></div>
          </Card>
          <Card title={`PCI reuse (${c.pci_reuse.length} other cells with ${c.pci_kind} ${c.pci})`}>
            {c.pci_reuse.length === 0 ? <p className="text-sm text-slate-400">No reuse in the dataset.</p> : (
              <table className="tbl"><thead><tr><th>Site</th><th>Identity</th><th>Distance</th></tr></thead>
                <tbody>{c.pci_reuse.map((p) => <tr key={p.cell_id}><td><Link className="text-sky-400" to={`/cell/${p.cell_id}`}>{p.site_label}</Link></td><td className="mono">{p.cell_identity}</td><td>{(p.distance_m / 1000).toFixed(2)} km</td></tr>)}</tbody></table>
            )}
            {c.notes.map((n, i) => <div key={i} className="mt-2"><Note>{n}</Note></div>)}
          </Card>
        </div>
      )}
    </Page>
  );
}

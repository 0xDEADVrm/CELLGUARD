"""PDF/CSV/ZIP report generation with UTC timestamps, provenance and simulated/real labels."""
from __future__ import annotations

import csv
import io
from xml.sax.saxutils import escape
import json
import zipfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet  # noqa: E402
from reportlab.lib.units import mm  # noqa: E402
from reportlab.platypus import (Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,  # noqa: E402
                                TableStyle)

from app.core.config import get_settings  # noqa: E402
from app.core.hashchain import canonical  # noqa: E402
from app.core.timeutil import iso, utcnow  # noqa: E402
from app.forensics import signing  # noqa: E402
from app.forensics.evidence import sha256_bytes, verify_custody_chain  # noqa: E402

_ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=_ss["Heading1"], textColor=colors.HexColor("#0f2a44"))
H2 = ParagraphStyle("h2", parent=_ss["Heading2"], textColor=colors.HexColor("#1b5e8a"))
BODY = ParagraphStyle("b", parent=_ss["BodyText"], fontSize=9, leading=12)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=7.5, leading=9.5)
BANNER = ParagraphStyle("ban", parent=BODY, textColor=colors.HexColor("#8a4b00"), fontSize=8.5)


HDR = ParagraphStyle("hdr", parent=SMALL, textColor=colors.white, fontName="Helvetica-Bold")


def _table(rows, widths=None, header=True):
    t = Table([[Paragraph(str(c), HDR if header and i == 0 else SMALL) for c in r] for i, r in enumerate(rows)],
              colWidths=widths, repeatRows=1 if header else 0)
    st = [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#9aa9b8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
    if header:
        st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f2a44")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white)]
    t.setStyle(TableStyle(st))
    return t


def _fig_to_img(fig, width_mm=170):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    buf.seek(0)
    w, h = fig.get_size_inches()
    return Image(buf, width=width_mm * mm, height=width_mm * mm * h / w)


def _doc(buf, title):
    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.drawString(15 * mm, 10 * mm, f"CELLGUARD v{get_settings().version} • {title} • generated {iso(utcnow())} (UTC)")
        canvas.drawRightString(195 * mm, 10 * mm, f"page {doc.page}")
        canvas.restoreState()
    return SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm,
                             bottomMargin=18 * mm, title=title), footer


SIM_BANNER = ("DATA STATUS: content derives from SIMULATED / synthetic sources and isolated lab exercises unless a "
              "row is explicitly labelled otherwise. It contains no real subscriber data.")


def case_report_pdf(db, case, alerts) -> bytes:
    buf = io.BytesIO()
    doc, footer = _doc(buf, f"Forensic case report {case.case_number}")
    el = [Paragraph(f"Forensic Case Report — {case.case_number}", H1), Paragraph(SIM_BANNER, BANNER), Spacer(1, 4)]
    el.append(_table([["Field", "Value"], ["Title", case.title], ["Purpose", case.purpose],
                      ["Authorization reference", case.authorization_ref], ["Scope", case.scope],
                      ["Investigator role", case.investigator_role], ["Created by", case.created_by],
                      ["Created (UTC)", iso(case.created_at)], ["Status", case.status]], [45 * mm, 135 * mm]))
    el += [Spacer(1, 6), Paragraph("1. Evidence manifest", H2)]
    rows = [["Evidence #", "Description / source", "Method / tool", "Acquired (UTC) / by", "Size", "SHA-256"]]
    for e in case.evidence:
        rows.append([e.evidence_number, f"{e.description}<br/><i>{e.source}</i><br/>[{e.data_status}]",
                     f"{e.collection_method}<br/>{e.tool_name} {e.tool_version}", f"{iso(e.acquired_at)}<br/>{e.acquired_by}",
                     f"{e.size_bytes} B", f"<font face='Courier' size='6'>{e.hash_sha256}</font>"])
    el.append(_table(rows, [24 * mm, 42 * mm, 30 * mm, 30 * mm, 14 * mm, 40 * mm]))
    el += [Spacer(1, 6), Paragraph("2. Chain of custody (hash-chained, append-only)", H2)]
    from app.models import CustodyEvent
    for e in case.evidence:
        chain = verify_custody_chain(db, e.id)
        el.append(Paragraph(f"<b>{e.evidence_number}</b> — chain integrity: "
                            f"{'VALID' if chain['valid'] else 'BROKEN'} ({chain['events']} events)", BODY))
        evs = db.query(CustodyEvent).filter(CustodyEvent.evidence_id == e.id).order_by(CustodyEvent.id).all()
        el.append(_table([["UTC time", "Actor", "Action", "Notes", "Event hash"]] +
                         [[iso(c.timestamp_utc), c.actor, c.action, c.notes,
                           f"<font face='Courier' size='5.5'>{c.event_hash[:32]}…</font>"] for c in evs],
                         [38 * mm, 24 * mm, 20 * mm, 50 * mm, 48 * mm]))
        el.append(Spacer(1, 3))
    el += [Paragraph("3. Linked alerts", H2)]
    if alerts:
        el.append(_table([["ID", "Severity", "Category", "Title", "Classification", "Disposition", "Created (UTC)"]] +
                         [[a.id, a.severity, a.category, a.title, a.classification, a.disposition or "—",
                           iso(a.created_at)] for a in alerts]))
    else:
        el.append(Paragraph("No alerts linked.", BODY))
    el += [Paragraph("4. Investigator notes", H2)]
    for n in case.notes:
        el.append(Paragraph(f"<b>{iso(n.created_at)} — {n.author}:</b> {n.text}", BODY))
    if not case.notes:
        el.append(Paragraph("None recorded.", BODY))
    el += [Paragraph("5. Methodology", H2), Paragraph(
        "Evidence originals were written once to restricted storage and set read-only. SHA-256 digests were computed "
        "at acquisition and recomputed at each verification/export. Every access, verification and export is recorded "
        "as a custody event whose hash chains to the previous event, making silent modification or deletion detectable.",
        BODY)]
    el += [Paragraph("6. Limitations", H2), Paragraph(
        "A matching hash demonstrates integrity relative to the hashed copy only; it does not establish authorship, "
        "truth of content, or legal admissibility. Admissibility in India depends on the Bharatiya Sakshya Adhiniyam, "
        "2023 (including the certificate requirement for electronic records), procedure and competent testimony. "
        "Timestamps come from the host system clock (UTC) without a trusted timestamping authority.", BODY)]
    el += [Paragraph("7. Reviewer sign-off", H2),
           _table([["Role", "Name", "Signature", "Date (UTC)"], ["Investigator", "", "", ""], ["Reviewer", "", "", ""]],
                  [40 * mm, 50 * mm, 50 * mm, 40 * mm])]
    doc.build(el, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def alerts_report_pdf(alerts, title="Alert summary report") -> bytes:
    buf = io.BytesIO()
    doc, footer = _doc(buf, title)
    el = [Paragraph(title, H1), Paragraph(SIM_BANNER, BANNER), Spacer(1, 4)]
    sev = ["critical", "high", "medium", "low"]
    counts = [sum(a.severity == s for a in alerts) for s in sev]
    cats = sorted({a.category for a in alerts})
    fig, axes = plt.subplots(1, 2, figsize=(9, 3))
    axes[0].bar(sev, counts, color=["#7a1f1f", "#c0392b", "#d68910", "#2e86c1"])
    axes[0].set_title("Alerts by severity")
    axes[1].barh(cats or ["none"], [sum(a.category == c for a in alerts) for c in cats] or [0], color="#1b5e8a")
    axes[1].set_title("Alerts by category")
    fig.tight_layout()
    el += [_fig_to_img(fig), Spacer(1, 4)]
    el.append(_table([["ID", "UTC", "Severity", "Category", "Title", "Score (kind)", "Confidence", "Status"]] +
                     [[a.id, iso(a.created_at), a.severity, a.category, a.title,
                       f"{a.score:.3g} ({a.score_kind})" if a.score is not None else "—", a.confidence, a.status]
                      for a in alerts[:400]],
                     [10 * mm, 30 * mm, 15 * mm, 25 * mm, 50 * mm, 20 * mm, 15 * mm, 15 * mm]))
    el.append(Spacer(1, 4))
    el.append(Paragraph("Scores marked 'ranking' are anomaly-ranking signals, not probabilities of attack. An alert is "
                        "an observation until an analyst records a disposition.", SMALL))
    doc.build(el, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def _g(v, digits: int = 4) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return f"{v:.{digits}g}"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_g(x, digits) for x in v) + "]"
    return str(v)


def evaluation_report_pdf(ev: dict, validation: dict | None = None) -> bytes:
    """Accuracy report: held-out detection evaluation + (optionally) the scientific validation suite."""
    buf = io.BytesIO()
    doc, footer = _doc(buf, "Accuracy & evaluation report")
    el = [Paragraph("Anomaly Detection — Held-out Evaluation", H1), Paragraph(SIM_BANNER, BANNER), Spacer(1, 4)]
    d = ev["dataset"]
    el.append(Paragraph(f"Seed {ev['seed']}; ruleset {ev['ruleset_version']}; model {ev['model_version']}; "
                        f"window {ev['window_reports']} reports; thresholds at {ev['target_fpr_validation']:.1%} "
                        f"validation FPR. Train {d['train']['windows']} windows (normal only); validation "
                        f"{d['validation']['windows']}; test {d['test']['windows']} windows "
                        f"({d['test']['anomalous_windows']} anomalous).", BODY))
    rows = [["Detector", "Precision", "Recall", "F1", "FPR", "FNR", "F1 95% CI", "Event det.", "Latency med/p90 (s)"]]
    r = ev["results"]
    w = r["rules_only"]["window"]
    e = r["rules_only"]["event"]
    rows.append(["rules only", f"{w['precision']:.3f}", f"{w['recall']:.3f}", f"{w['f1']:.3f}", f"{w['fpr']:.4f}",
                 f"{w['fnr']:.3f}", "[{:.3f}, {:.3f}]".format(*r["rules_only"]["ci95"]["f1"]),
                 f"{e['event_detection_rate']:.2f}", f"{_g(e['latency_s_median'])}/{_g(e['latency_s_p90'])}"])
    for k, v in r.items():
        if k == "rules_only":
            continue
        c = v["combined_rules_or_ml"]
        w, e = c["window"], c["event"]
        rows.append([f"rules OR {k}", f"{w['precision']:.3f}", f"{w['recall']:.3f}", f"{w['f1']:.3f}",
                     f"{w['fpr']:.4f}", f"{w['fnr']:.3f}", "[{:.3f}, {:.3f}]".format(*c["ci95"]["f1"]),
                     f"{e['event_detection_rate']:.2f}", f"{_g(e['latency_s_median'])}/{_g(e['latency_s_p90'])}"])
    el.append(_table(rows))
    best = ev["selected_detector"]
    c = r[best]["combined_rules_or_ml"]["window"]
    fig, ax = plt.subplots(figsize=(3.2, 3))
    cm = [[c["tn"], c["fp"]], [c["fn"], c["tp"]]]
    ax.imshow(cm, cmap="Blues")
    for i in range(2):
        for j in range(2):
            ax.text(j, i, cm[i][j], ha="center", va="center", color="black")
    ax.set_xticks([0, 1], ["pred normal", "pred anomaly"])
    ax.set_yticks([0, 1], ["normal", "anomaly"])
    ax.set_title(f"Confusion matrix: rules OR {best}")
    el += [Spacer(1, 6), _fig_to_img(fig, 80)]
    el.append(Paragraph("Per-class event detection rate (selected detector): " + ", ".join(
        f"{k}: {v:.2f}" for k, v in r[best]["combined_rules_or_ml"]["event"]["per_class_detection_rate"].items()), BODY))
    el.append(Paragraph("These results characterise performance on the synthetic benchmark only and must not be "
                        "quoted as real-world accuracy. Re-run on authorized field data before any operational claim.",
                        BANNER))
    if validation:
        sm = validation["summary"]
        el += [PageBreak(), Paragraph("Scientific Validation Suite", H1),
               Paragraph(f"Run {validation.get('run_at', '')}: {sm['passed']}/{sm['checks']} checks passed"
                         f"{' (fast mode: fewer trials)' if validation.get('fast_mode') else ''}. Each estimator is "
                         "compared with an analytical or published reference value on inputs with known ground truth.",
                         BODY), Spacer(1, 4)]
        rows = [["Check", "Result", "Reference", "Tolerance", "Pass"]]
        for sec in validation["sections"].values():
            for c in sec.get("checks", []):
                res = c["result"]
                if isinstance(res, dict):
                    res = f"RMSE {_g(res.get('rmse'), 3)}, bias {_g(res.get('bias'), 3)}"
                rows.append([escape(c["check"]), escape(_g(res, 7)), escape(_g(c["reference"], 7)), escape(str(c["tolerance"])),
                             "PASS" if c["passed"] else "FAIL"])
        el.append(_table(rows, widths=[70 * mm, 40 * mm, 28 * mm, 22 * mm, 12 * mm]))
        nf = validation["sections"].get("noise_floor", {}).get("bursty_channel")
        if nf:
            el.append(Paragraph(f"Known limitation (characterisation, not a check): bursty TDMA channel noise-floor bias "
                                f"{nf['bias']:+.2f} dB (RMSE {nf['rmse']:.2f} dB) caused by gating splatter.", BODY))
    doc.build(el, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def alerts_csv(alerts) -> bytes:
    s = io.StringIO()
    w = csv.writer(s)
    w.writerow(["id", "created_utc", "severity", "category", "title", "classification", "score", "score_kind",
                "confidence", "status", "disposition", "detector", "detector_version", "data_status", "case_id"])
    for a in alerts:
        w.writerow([a.id, iso(a.created_at), a.severity, a.category, a.title, a.classification, a.score, a.score_kind,
                    a.confidence, a.status, a.disposition, a.detector, a.detector_version, a.data_status, a.case_id])
    return s.getvalue().encode()


def case_bundle_zip(db, case, alerts, actor: str) -> tuple[bytes, dict]:
    """Evidence export: originals + manifest.json + Ed25519 signature + SHA256SUMS + PDF report."""
    from app.forensics.evidence import add_custody, sha256_file
    from app.models import CustodyEvent
    items = []
    for e in case.evidence:
        actual = sha256_file(Path(e.file_uri))
        add_custody(db, e, actor, "exported", f"Included in export bundle; hash {'match' if actual == e.hash_sha256 else 'MISMATCH'}", actual)
        items.append({"evidence_number": e.evidence_number, "description": e.description, "source": e.source,
                      "collection_method": e.collection_method, "tool": f"{e.tool_name} {e.tool_version}",
                      "time_source": e.time_source, "acquired_at_utc": iso(e.acquired_at), "acquired_by": e.acquired_by,
                      "original_filename": e.original_filename, "size_bytes": e.size_bytes,
                      "sha256_at_acquisition": e.hash_sha256, "sha256_at_export": actual,
                      "integrity": "match" if actual == e.hash_sha256 else "MISMATCH",
                      "data_status": e.data_status, "limitations": e.limitations,
                      "bundle_path": f"evidence/{Path(e.file_uri).name}"})
    db.flush()
    custody = {e.evidence_number: [{"utc": iso(c.timestamp_utc), "actor": c.actor, "action": c.action, "notes": c.notes,
                                    "previous_event_hash": c.previous_event_hash, "event_hash": c.event_hash}
                                   for c in db.query(CustodyEvent).filter(CustodyEvent.evidence_id == e.id).order_by(CustodyEvent.id)]
               for e in case.evidence}
    manifest = {"format": "cellguard-evidence-manifest/1", "generated_at_utc": iso(utcnow()), "generated_by": actor,
                "tool": f"CELLGUARD {get_settings().version}",
                "case": {"case_number": case.case_number, "title": case.title, "purpose": case.purpose,
                         "authorization_ref": case.authorization_ref, "scope": case.scope, "status": case.status},
                "evidence": items, "custody": custody,
                "alerts": [{"id": a.id, "severity": a.severity, "category": a.category, "title": a.title,
                            "classification": a.classification, "disposition": a.disposition} for a in alerts],
                "statement": "SHA-256 values demonstrate integrity relative to the acquisition copy only."}
    mbytes = json.dumps(manifest, indent=2, sort_keys=True).encode()
    key = signing.load_or_create()
    sig = key.sign(canonical(manifest))
    pdf = case_report_pdf(db, case, alerts)
    buf = io.BytesIO()
    sums = []
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for e in case.evidence:
            data = Path(e.file_uri).read_bytes()
            name = f"evidence/{Path(e.file_uri).name}"
            z.writestr(name, data)
            sums.append(f"{sha256_bytes(data)}  {name}")
        z.writestr("manifest.json", mbytes)
        z.writestr("manifest.sig.ed25519.hex", sig.hex())
        z.writestr("manifest_signing_public_key.pem", signing.public_key_pem())
        z.writestr("report.pdf", pdf)
        sums += [f"{sha256_bytes(mbytes)}  manifest.json", f"{sha256_bytes(pdf)}  report.pdf"]
        z.writestr("SHA256SUMS", "\n".join(sums) + "\n")
        z.writestr("VERIFY.txt", "1) sha256sum -c SHA256SUMS\n2) Verify manifest.sig over canonical JSON "
                                 "(sorted keys, no whitespace, non-ASCII escaped as \\uXXXX) of manifest.json with the included Ed25519 public key:\n"
                                 "   python scripts/verify_bundle.py <bundle.zip>\n")
    return buf.getvalue(), {"manifest_sha256": sha256_bytes(mbytes), "items": len(items)}

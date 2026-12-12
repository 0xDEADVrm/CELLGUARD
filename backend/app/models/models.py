"""ORM models. Mirrors spec §5 (data model) with provenance on every observation.

Geometry is stored as WGS-84 latitude/longitude (EPSG:4326) with an explicit
coordinate-precision field. On PostgreSQL, `scripts/postgis_init.sql` (applied by init_db)
adds a generated geography column + GiST index for spatial queries.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.timeutil import utcnow

# Data-status vocabulary (spec §4.1): never mix silently.
DATA_STATUS = ("VERIFIED_SOURCE", "DERIVED", "ESTIMATED", "SIMULATED")


class User(Base):
    __tablename__ = "app_user"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32))  # viewer|analyst|investigator|admin
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NetworkSource(Base):
    __tablename__ = "network_source"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    source_type: Mapped[str] = mapped_column(String(32))  # synthetic|public|licensed|lab
    provider: Mapped[str] = mapped_column(String(128))
    license_or_authority_ref: Mapped[str] = mapped_column(String(255))
    trust_level: Mapped[str] = mapped_column(String(16))  # high|medium|low
    last_sync: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    notes: Mapped[str] = mapped_column(Text, default="")


class CellSite(Base):
    __tablename__ = "cell_site"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_label: Mapped[str] = mapped_column(String(64), index=True)
    latitude: Mapped[float] = mapped_column(Float)
    longitude: Mapped[float] = mapped_column(Float)
    crs: Mapped[str] = mapped_column(String(16), default="EPSG:4326")
    coord_precision_m: Mapped[float] = mapped_column(Float, default=10.0)
    height_m: Mapped[float] = mapped_column(Float, default=30.0)
    source_id: Mapped[int] = mapped_column(ForeignKey("network_source.id"))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    data_status: Mapped[str] = mapped_column(String(20))
    source: Mapped[NetworkSource] = relationship()
    cells: Mapped[list[Cell]] = relationship(back_populates="site", cascade="all, delete-orphan")


class Cell(Base):
    __tablename__ = "cell"
    __table_args__ = (UniqueConstraint("mcc", "mnc", "rat", "cell_identity", name="uq_global_cell"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("cell_site.id"), index=True)
    rat: Mapped[str] = mapped_column(String(4))  # 2G|3G|4G|5G
    mcc: Mapped[str] = mapped_column(String(3))
    mnc: Mapped[str] = mapped_column(String(3))
    lac_tac: Mapped[int] = mapped_column(Integer)  # LAC for 2G/3G, TAC for 4G/5G
    cell_identity: Mapped[int] = mapped_column(BigInteger)  # CI / UC-Id / ECI(28b) / NCI(36b)
    node_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # eNB/gNB id
    local_cell_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pci: Mapped[int | None] = mapped_column(Integer, nullable=True)  # PCI/PSC/BSIC-like
    band: Mapped[str] = mapped_column(String(16))
    arfcn: Mapped[int | None] = mapped_column(Integer, nullable=True)  # (E/NR-)ARFCN
    dl_freq_mhz: Mapped[float | None] = mapped_column(Float, nullable=True)
    bandwidth_mhz: Mapped[float | None] = mapped_column(Float, nullable=True)
    azimuth_deg: Mapped[float | None] = mapped_column(Float, nullable=True)
    tx_power_dbm: Mapped[float | None] = mapped_column(Float, nullable=True)
    data_status: Mapped[str] = mapped_column(String(20))
    last_updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    site: Mapped[CellSite] = relationship(back_populates="cells")


class Measurement(Base):
    __tablename__ = "measurement"
    id: Mapped[int] = mapped_column(primary_key=True)
    cell_id: Mapped[int] = mapped_column(ForeignKey("cell.id"), index=True)
    metric: Mapped[str] = mapped_column(String(16))  # RSSI|RSRP|RSRQ|SINR|SNR|NOISE_FLOOR
    value: Mapped[float | None] = mapped_column(Float, nullable=True)  # NULL = missing (never 0)
    missing_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    unit: Mapped[str] = mapped_column(String(8))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    method: Mapped[str] = mapped_column(String(128))
    calibration_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    uncertainty: Mapped[float | None] = mapped_column(Float, nullable=True)  # 1-sigma, same unit
    data_status: Mapped[str] = mapped_column(String(20))
    source_id: Mapped[int] = mapped_column(ForeignKey("network_source.id"))
    probe_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    probe_lon: Mapped[float | None] = mapped_column(Float, nullable=True)


class SignalCapture(Base):
    __tablename__ = "signal_capture"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(128))
    file_uri: Mapped[str] = mapped_column(String(512))
    hash_sha256: Mapped[str] = mapped_column(String(64))
    sample_rate_hz: Mapped[float] = mapped_column(Float)
    center_frequency_hz: Mapped[float] = mapped_column(Float)
    bandwidth_hz: Mapped[float] = mapped_column(Float)
    sample_format: Mapped[str] = mapped_column(String(16), default="complex64")
    num_samples: Mapped[int] = mapped_column(Integer)
    receiver: Mapped[str] = mapped_column(String(128))
    gain_db: Mapped[float | None] = mapped_column(Float, nullable=True)
    calibration_date: Mapped[str | None] = mapped_column(String(32), nullable=True)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    data_status: Mapped[str] = mapped_column(String(20))
    ground_truth: Mapped[dict] = mapped_column(JSON, default=dict)  # for synthetic captures only
    source_id: Mapped[int] = mapped_column(ForeignKey("network_source.id"))


class AnalysisRun(Base):
    __tablename__ = "analysis_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    capture_id: Mapped[int | None] = mapped_column(ForeignKey("signal_capture.id"), nullable=True)
    algorithm: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(16))
    parameters_json: Mapped[dict] = mapped_column(JSON)
    summary_json: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))


class Alert(Base):
    __tablename__ = "alert"
    id: Mapped[int] = mapped_column(primary_key=True)
    category: Mapped[str] = mapped_column(String(32), index=True)
    # RF_ANOMALY|NETWORK_IDENTITY|PROTOCOL_SECURITY|CERTIFICATE|DATA_QUALITY|SYSTEM_HEALTH|FORENSIC
    severity: Mapped[str] = mapped_column(String(10), index=True)  # critical|high|medium|low
    title: Mapped[str] = mapped_column(String(255))
    classification: Mapped[str] = mapped_column(String(48), default="UNCLASSIFIED_OBSERVATION")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_kind: Mapped[str] = mapped_column(String(32), default="rule")  # rule|ranking|calibrated_probability
    confidence: Mapped[str] = mapped_column(String(16), default="medium")
    explanation: Mapped[str] = mapped_column(Text)
    recommended_action: Mapped[str] = mapped_column(Text, default="")
    telemetry: Mapped[dict] = mapped_column(JSON, default=dict)
    evidence_refs: Mapped[list] = mapped_column(JSON, default=list)
    detector: Mapped[str] = mapped_column(String(64))
    detector_version: Mapped[str] = mapped_column(String(16))
    data_status: Mapped[str] = mapped_column(String(20), default="SIMULATED")
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|acknowledged|resolved
    disposition: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # disposition: true_positive|false_positive|benign|needs_more_data|confirmed_incident
    analyst_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    observation_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    observation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("case_record.id"), nullable=True)


class LabScenarioRun(Base):
    __tablename__ = "lab_scenario_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_key: Mapped[str] = mapped_column(String(64))
    scenario_version: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expected_detection: Mapped[str] = mapped_column(Text)
    observed_detection: Mapped[str] = mapped_column(Text, default="")
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    timeline: Mapped[list] = mapped_column(JSON, default=list)
    detection_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    safety_scope: Mapped[str] = mapped_column(String(255))
    run_by: Mapped[str] = mapped_column(String(64))


class TestIdentity(Base):
    __tablename__ = "test_identity"
    id: Mapped[int] = mapped_column(primary_key=True)
    synthetic_sim_id: Mapped[str] = mapped_column(String(32))  # clearly synthetic, test PLMN 001-01
    synthetic_device_id: Mapped[str] = mapped_column(String(32))
    lab_ip: Mapped[str] = mapped_column(String(45))  # RFC 5737 / RFC 1918 lab ranges only
    scenario_key: Mapped[str] = mapped_column(String(64))


class CaseRecord(Base):
    __tablename__ = "case_record"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_number: Mapped[str] = mapped_column(String(32), unique=True)
    title: Mapped[str] = mapped_column(String(255))
    purpose: Mapped[str] = mapped_column(Text)
    authorization_ref: Mapped[str] = mapped_column(String(255))
    scope: Mapped[str] = mapped_column(Text)
    investigator_role: Mapped[str] = mapped_column(String(32))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|under_review|closed
    evidence: Mapped[list[EvidenceItem]] = relationship(back_populates="case")
    notes: Mapped[list[CaseNote]] = relationship(back_populates="case")


class EvidenceItem(Base):
    __tablename__ = "evidence_item"
    id: Mapped[int] = mapped_column(primary_key=True)
    evidence_number: Mapped[str] = mapped_column(String(40), unique=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("case_record.id"), index=True)
    description: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(255))
    collection_method: Mapped[str] = mapped_column(String(255))
    tool_name: Mapped[str] = mapped_column(String(64))
    tool_version: Mapped[str] = mapped_column(String(32))
    time_source: Mapped[str] = mapped_column(String(64), default="system clock (UTC)")
    original_filename: Mapped[str] = mapped_column(String(255))
    file_uri: Mapped[str] = mapped_column(String(512))
    size_bytes: Mapped[int] = mapped_column(Integer)
    hash_sha256: Mapped[str] = mapped_column(String(64))
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    acquired_by: Mapped[str] = mapped_column(String(64))
    limitations: Mapped[str] = mapped_column(Text, default="")
    data_status: Mapped[str] = mapped_column(String(20), default="SIMULATED")
    case: Mapped[CaseRecord] = relationship(back_populates="evidence")


class CaseNote(Base):
    __tablename__ = "case_note"
    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("case_record.id"), index=True)
    author: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    case: Mapped[CaseRecord] = relationship(back_populates="notes")


class CustodyEvent(Base):
    """Append-only, hash-chained chain-of-custody log (per evidence item)."""
    __tablename__ = "custody_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    evidence_id: Mapped[int] = mapped_column(ForeignKey("evidence_item.id"), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))  # acquired|accessed|verified|exported|transferred|analyzed
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    notes: Mapped[str] = mapped_column(Text, default="")
    hash_at_event: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous_event_hash: Mapped[str] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64))


class AuditEvent(Base):
    """Append-only, hash-chained application audit trail."""
    __tablename__ = "audit_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    object_type: Mapped[str] = mapped_column(String(48))
    object_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    outcome: Mapped[str] = mapped_column(String(16))  # success|denied|failure
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    previous_event_hash: Mapped[str] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64))


class LocalizationRun(Base):
    """One source-localization ("reverse signal tracing") run: inputs, measurements, estimate and,
    for synthetic scenarios, the ground truth and the achieved error."""
    __tablename__ = "localization_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(16))  # scenario | measurements
    emitter_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(24))  # localized | not_localizable
    quality: Mapped[str | None] = mapped_column(String(16), nullable=True)
    est_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    est_lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    semi_major_95_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_m: Mapped[float | None] = mapped_column(Float, nullable=True)  # synthetic only
    data_status: Mapped[str] = mapped_column(String(20))
    algo_version: Mapped[str] = mapped_column(String(16))
    params: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict] = mapped_column(JSON)
    alert_ids: Mapped[list] = mapped_column(JSON, default=list)


class ModelRegistry(Base):
    __tablename__ = "model_registry"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(16))
    algorithm: Mapped[str] = mapped_column(String(64))
    parameters_json: Mapped[dict] = mapped_column(JSON)
    metrics_json: Mapped[dict] = mapped_column(JSON)
    dataset_json: Mapped[dict] = mapped_column(JSON)
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class SystemSetting(Base):
    __tablename__ = "system_setting"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------------------------------------------------------ v2.1: user activity monitoring


class ActivityEvent(Base):
    """Per-user activity trail written by the gateway (page views, analyses, downloads, changes,
    sign-in/out). Hash-chained like the audit log so deletions/edits are detectable. Holds no request
    bodies of secrets: sensitive keys are redacted before storage (gateway ActivityLogger)."""
    __tablename__ = "activity_event"
    id: Mapped[int] = mapped_column(primary_key=True)
    timestamp_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    category: Mapped[str] = mapped_column(String(16), index=True)  # view|analyze|download|modify|login|logout|denied
    module: Mapped[str] = mapped_column(String(48))
    action: Mapped[str] = mapped_column(String(128))
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(255))
    status: Mapped[int] = mapped_column(Integer)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    previous_event_hash: Mapped[str] = mapped_column(String(64))
    event_hash: Mapped[str] = mapped_column(String(64))


class UserPresence(Base):
    """Last-seen state per user (updated on every authenticated request, including polls)."""
    __tablename__ = "user_presence"
    username: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_seen_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_page: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_login_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_logout_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ------------------------------------------------------------------ v2.1: live (real-time) ingestion


class LiveDevice(Base):
    """A registered receive-only sensor: the operator's own phone (modem cell-info + location) or an
    SDR spectrum sensor at a fixed, surveyed position. Authenticates with a random device token of which
    only the SHA-256 is stored."""
    __tablename__ = "live_device"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16))  # phone|sdr
    token_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    token_hint: Mapped[str] = mapped_column(String(12))
    authorization_ref: Mapped[str] = mapped_column(String(255))
    owner: Mapped[str] = mapped_column(String(64))
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)  # fixed sensors only
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    position_precision_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    records_received: Mapped[int] = mapped_column(Integer, default=0)
    # v2.4 (migration 0002): agent health reported by heartbeats
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    agent_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    diagnostics: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    clock_offset_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_seq: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LiveCellObservation(Base):
    """One modem cell-info record from a registered phone (serving or neighbour cell). Values are the
    modem's own reports (MEASURED, uncalibrated handset); missing values stay NULL."""
    __tablename__ = "live_cell_observation"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("live_device.id"), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    rat: Mapped[str] = mapped_column(String(4))
    mcc: Mapped[str | None] = mapped_column(String(3), nullable=True)
    mnc: Mapped[str | None] = mapped_column(String(3), nullable=True)
    lac_tac: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cell_identity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    pci: Mapped[int | None] = mapped_column(Integer, nullable=True)
    arfcn: Mapped[int | None] = mapped_column(Integer, nullable=True)
    registered: Mapped[bool] = mapped_column(Boolean, default=False)
    rsrp: Mapped[float | None] = mapped_column(Float, nullable=True)
    rsrq: Mapped[float | None] = mapped_column(Float, nullable=True)
    sinr: Mapped[float | None] = mapped_column(Float, nullable=True)
    rssi: Mapped[float | None] = mapped_column(Float, nullable=True)
    probe_lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    probe_lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    probe_accuracy_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    matched_cell_id: Mapped[int | None] = mapped_column(ForeignKey("cell.id"), nullable=True)
    match_source: Mapped[str | None] = mapped_column(String(16), nullable=True)  # reference|observed|None
    # v2.4 provenance (migration 0002). NULL on rows ingested before v2.4.
    event_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    seq: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    schema_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    batch_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    measurement_source: Mapped[str | None] = mapped_column(String(16), nullable=True)  # live|replay
    location_source: Mapped[str | None] = mapped_column(String(16), nullable=True)  # gps|network|passive|none
    location_age_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    validation_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # valid|valid_with_warnings
    validation_warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    ingest_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_record_id: Mapped[int | None] = mapped_column(ForeignKey("live_raw_record.id"), nullable=True)
    transition: Mapped[str | None] = mapped_column(String(32), nullable=True)  # agent-reported rat/cell change


class LiveSpectrumSweep(Base):
    """One receive-only power sweep from an SDR sensor (e.g. rtl_power). Power is uncalibrated
    relative dB unless the device has a calibration reference."""
    __tablename__ = "live_spectrum_sweep"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("live_device.id"), index=True)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    f_start_hz: Mapped[float] = mapped_column(Float)
    f_stop_hz: Mapped[float] = mapped_column(Float)
    bin_hz: Mapped[float] = mapped_column(Float)
    power_db: Mapped[list] = mapped_column(JSON)  # per-bin, possibly decimated for storage
    noise_floor_db: Mapped[float] = mapped_column(Float)
    occupancy: Mapped[float] = mapped_column(Float)
    peak_hz: Mapped[float] = mapped_column(Float)
    peak_db: Mapped[float] = mapped_column(Float)
    band_power_db: Mapped[dict] = mapped_column(JSON, default=dict)  # sub-band key -> mean power


# ------------------------------------------------------------------ v2.4: pipeline, baselines, field sessions


class SchemaMigration(Base):
    """Applied schema migrations (app/core/migrations.py). Additive only; see docs/MIGRATIONS.md."""
    __tablename__ = "schema_migration"
    version: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    checksum: Mapped[str] = mapped_column(String(64))
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LiveRawRecord(Base):
    """The record exactly as the sensor sent it (canonical JSON + SHA-256), kept separate from the derived
    observation so the analysis can be reproduced and the raw evidence verified."""
    __tablename__ = "live_raw_record"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("live_device.id"), index=True)
    batch_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    event_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    payload: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))


class LiveIngestBatch(Base):
    """One delivery from a sensor (cells, sweeps or heartbeat) with its outcome and timing."""
    __tablename__ = "live_ingest_batch"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("live_device.id"), index=True)
    batch_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(16))  # cells|sweeps|heartbeat
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    records: Mapped[int] = mapped_column(Integer, default=0)
    accepted: Mapped[int] = mapped_column(Integer, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    processing_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    seq_first: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    seq_last: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    seq_gaps: Mapped[int] = mapped_column(Integer, default=0)


class LiveRejectedRecord(Base):
    """A record that failed validation. Kept (not discarded) with the reason, for data-quality reporting."""
    __tablename__ = "live_rejected_record"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("live_device.id"), index=True)
    batch_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    reason: Mapped[str] = mapped_column(String(255))
    raw_record_id: Mapped[int | None] = mapped_column(ForeignKey("live_raw_record.id"), nullable=True)


class LiveHeartbeat(Base):
    """Agent heartbeat: queue depth, collection health and clock offset, as reported by the agent."""
    __tablename__ = "live_heartbeat"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("live_device.id"), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    clock_offset_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    queue_depth: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uptime_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    agent_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[dict] = mapped_column(JSON, default=dict)


class FieldSession(Base):
    """A named field test: one authorized device over a time window, with its collection configuration."""
    __tablename__ = "field_session"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    device_id: Mapped[int] = mapped_column(ForeignKey("live_device.id"), index=True)
    mode: Mapped[str] = mapped_column(String(16), default="moving")  # stationary|moving
    test_area: Mapped[str] = mapped_column(String(255), default="")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    authorization_ref: Mapped[str] = mapped_column(String(255))
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("case_record.id"), nullable=True)
    evidence_id: Mapped[int | None] = mapped_column(ForeignKey("evidence_item.id"), nullable=True)
    last_export_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)


class NetworkBaseline(Base):
    """Statistics of the user's own field observations for one scope (PLMN+RAT or one cell). Derived from field
    data, never operator-calibrated; frozen baselines are not recomputed."""
    __tablename__ = "network_baseline"
    __table_args__ = (UniqueConstraint("scope", "key", name="uq_baseline_scope_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(16))  # plmn_rat|cell
    key: Mapped[str] = mapped_column(String(96))
    mcc: Mapped[str | None] = mapped_column(String(3), nullable=True)
    mnc: Mapped[str | None] = mapped_column(String(3), nullable=True)
    rat: Mapped[str | None] = mapped_column(String(4), nullable=True)
    cell_identity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stats: Mapped[dict] = mapped_column(JSON, default=dict)
    samples: Mapped[int] = mapped_column(Integer, default=0)
    first_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confidence: Mapped[str] = mapped_column(String(16), default="low")
    frozen: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

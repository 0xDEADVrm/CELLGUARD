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

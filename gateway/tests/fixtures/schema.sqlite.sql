CREATE TABLE activity_event (
	id INTEGER NOT NULL, 
	timestamp_utc DATETIME NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	role VARCHAR(32), 
	category VARCHAR(16) NOT NULL, 
	module VARCHAR(48) NOT NULL, 
	action VARCHAR(128) NOT NULL, 
	method VARCHAR(8) NOT NULL, 
	path VARCHAR(255) NOT NULL, 
	status INTEGER NOT NULL, 
	duration_ms FLOAT, 
	ip VARCHAR(64), 
	user_agent VARCHAR(255), 
	filename VARCHAR(255), 
	bytes BIGINT, 
	content_sha256 VARCHAR(64), 
	detail JSON NOT NULL, 
	previous_event_hash VARCHAR(64) NOT NULL, 
	event_hash VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_activity_event_username ON activity_event (username);

CREATE INDEX ix_activity_event_timestamp_utc ON activity_event (timestamp_utc);

CREATE INDEX ix_activity_event_category ON activity_event (category);

CREATE TABLE app_user (
	id INTEGER NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	role VARCHAR(32) NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	failed_logins INTEGER NOT NULL, 
	locked_until DATETIME, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_app_user_username ON app_user (username);

CREATE TABLE audit_event (
	id INTEGER NOT NULL, 
	actor VARCHAR(64) NOT NULL, 
	action VARCHAR(64) NOT NULL, 
	object_type VARCHAR(48) NOT NULL, 
	object_id VARCHAR(64), 
	outcome VARCHAR(16) NOT NULL, 
	detail JSON NOT NULL, 
	timestamp_utc DATETIME NOT NULL, 
	previous_event_hash VARCHAR(64) NOT NULL, 
	event_hash VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE case_record (
	id INTEGER NOT NULL, 
	case_number VARCHAR(32) NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	purpose TEXT NOT NULL, 
	authorization_ref VARCHAR(255) NOT NULL, 
	scope TEXT NOT NULL, 
	investigator_role VARCHAR(32) NOT NULL, 
	created_by VARCHAR(64) NOT NULL, 
	created_at DATETIME NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (case_number)
);

CREATE TABLE lab_scenario_run (
	id INTEGER NOT NULL, 
	scenario_key VARCHAR(64) NOT NULL, 
	scenario_version VARCHAR(16) NOT NULL, 
	started_at DATETIME NOT NULL, 
	completed_at DATETIME, 
	expected_detection TEXT NOT NULL, 
	observed_detection TEXT NOT NULL, 
	passed BOOLEAN, 
	timeline JSON NOT NULL, 
	detection_latency_ms FLOAT, 
	safety_scope VARCHAR(255) NOT NULL, 
	run_by VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE live_device (
	id INTEGER NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	token_sha256 VARCHAR(64) NOT NULL, 
	token_hint VARCHAR(12) NOT NULL, 
	authorization_ref VARCHAR(255) NOT NULL, 
	owner VARCHAR(64) NOT NULL, 
	latitude FLOAT, 
	longitude FLOAT, 
	position_precision_m FLOAT, 
	notes TEXT NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	created_at DATETIME NOT NULL, 
	last_seen_at DATETIME, 
	last_ip VARCHAR(64), 
	records_received INTEGER NOT NULL, 
	last_heartbeat_at DATETIME, 
	agent_version VARCHAR(32), 
	diagnostics JSON, 
	clock_offset_s FLOAT, 
	last_seq BIGINT, 
	token_expires_at DATETIME, 
	PRIMARY KEY (id), 
	UNIQUE (name), 
	UNIQUE (token_sha256)
);

CREATE TABLE localization_run (
	id INTEGER NOT NULL, 
	created_at DATETIME NOT NULL, 
	created_by VARCHAR(64) NOT NULL, 
	mode VARCHAR(16) NOT NULL, 
	emitter_kind VARCHAR(32), 
	status VARCHAR(24) NOT NULL, 
	quality VARCHAR(16), 
	est_lat FLOAT, 
	est_lon FLOAT, 
	semi_major_95_m FLOAT, 
	error_m FLOAT, 
	data_status VARCHAR(20) NOT NULL, 
	algo_version VARCHAR(16) NOT NULL, 
	params JSON NOT NULL, 
	result JSON NOT NULL, 
	alert_ids JSON NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE model_registry (
	id INTEGER NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	version VARCHAR(16) NOT NULL, 
	algorithm VARCHAR(64) NOT NULL, 
	parameters_json JSON NOT NULL, 
	metrics_json JSON NOT NULL, 
	dataset_json JSON NOT NULL, 
	trained_at DATETIME NOT NULL, 
	is_active BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE network_baseline (
	id INTEGER NOT NULL, 
	scope VARCHAR(16) NOT NULL, 
	"key" VARCHAR(96) NOT NULL, 
	mcc VARCHAR(3), 
	mnc VARCHAR(3), 
	rat VARCHAR(4), 
	cell_identity BIGINT, 
	stats JSON NOT NULL, 
	samples INTEGER NOT NULL, 
	first_seen DATETIME, 
	last_seen DATETIME, 
	confidence VARCHAR(16) NOT NULL, 
	frozen BOOLEAN NOT NULL, 
	reviewed_by VARCHAR(64), 
	reviewed_at DATETIME, 
	notes TEXT NOT NULL, 
	computed_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_baseline_scope_key UNIQUE (scope, "key")
);

CREATE TABLE network_source (
	id INTEGER NOT NULL, 
	name VARCHAR(128) NOT NULL, 
	source_type VARCHAR(32) NOT NULL, 
	provider VARCHAR(128) NOT NULL, 
	license_or_authority_ref VARCHAR(255) NOT NULL, 
	trust_level VARCHAR(16) NOT NULL, 
	last_sync DATETIME NOT NULL, 
	notes TEXT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name)
);

CREATE TABLE schema_migration (
	version VARCHAR(8) NOT NULL, 
	name VARCHAR(128) NOT NULL, 
	checksum VARCHAR(64) NOT NULL, 
	applied_at DATETIME NOT NULL, 
	PRIMARY KEY (version)
);

CREATE TABLE system_setting (
	"key" VARCHAR(64) NOT NULL, 
	value JSON NOT NULL, 
	updated_by VARCHAR(64) NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY ("key")
);

CREATE TABLE test_identity (
	id INTEGER NOT NULL, 
	synthetic_sim_id VARCHAR(32) NOT NULL, 
	synthetic_device_id VARCHAR(32) NOT NULL, 
	lab_ip VARCHAR(45) NOT NULL, 
	scenario_key VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE user_presence (
	username VARCHAR(64) NOT NULL, 
	role VARCHAR(32), 
	last_seen_utc DATETIME NOT NULL, 
	last_ip VARCHAR(64), 
	last_page VARCHAR(255), 
	last_login_utc DATETIME, 
	last_logout_utc DATETIME, 
	PRIMARY KEY (username)
);

CREATE TABLE alert (
	id INTEGER NOT NULL, 
	category VARCHAR(32) NOT NULL, 
	severity VARCHAR(10) NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	classification VARCHAR(48) NOT NULL, 
	score FLOAT, 
	score_kind VARCHAR(32) NOT NULL, 
	confidence VARCHAR(16) NOT NULL, 
	explanation TEXT NOT NULL, 
	recommended_action TEXT NOT NULL, 
	telemetry JSON NOT NULL, 
	evidence_refs JSON NOT NULL, 
	detector VARCHAR(64) NOT NULL, 
	detector_version VARCHAR(16) NOT NULL, 
	data_status VARCHAR(20) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	disposition VARCHAR(32), 
	analyst_note TEXT, 
	observation_start DATETIME, 
	observation_end DATETIME, 
	created_at DATETIME NOT NULL, 
	case_id INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(case_id) REFERENCES case_record (id)
);

CREATE INDEX ix_alert_created_at ON alert (created_at);

CREATE INDEX ix_alert_severity ON alert (severity);

CREATE INDEX ix_alert_category ON alert (category);

CREATE TABLE case_note (
	id INTEGER NOT NULL, 
	case_id INTEGER NOT NULL, 
	author VARCHAR(64) NOT NULL, 
	text TEXT NOT NULL, 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(case_id) REFERENCES case_record (id)
);

CREATE INDEX ix_case_note_case_id ON case_note (case_id);

CREATE TABLE cell_site (
	id INTEGER NOT NULL, 
	site_label VARCHAR(64) NOT NULL, 
	latitude FLOAT NOT NULL, 
	longitude FLOAT NOT NULL, 
	crs VARCHAR(16) NOT NULL, 
	coord_precision_m FLOAT NOT NULL, 
	height_m FLOAT NOT NULL, 
	source_id INTEGER NOT NULL, 
	observed_at DATETIME NOT NULL, 
	data_status VARCHAR(20) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(source_id) REFERENCES network_source (id)
);

CREATE INDEX ix_cell_site_site_label ON cell_site (site_label);

CREATE TABLE evidence_item (
	id INTEGER NOT NULL, 
	evidence_number VARCHAR(40) NOT NULL, 
	case_id INTEGER NOT NULL, 
	description TEXT NOT NULL, 
	source VARCHAR(255) NOT NULL, 
	collection_method VARCHAR(255) NOT NULL, 
	tool_name VARCHAR(64) NOT NULL, 
	tool_version VARCHAR(32) NOT NULL, 
	time_source VARCHAR(64) NOT NULL, 
	original_filename VARCHAR(255) NOT NULL, 
	file_uri VARCHAR(512) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	hash_sha256 VARCHAR(64) NOT NULL, 
	acquired_at DATETIME NOT NULL, 
	acquired_by VARCHAR(64) NOT NULL, 
	limitations TEXT NOT NULL, 
	data_status VARCHAR(20) NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (evidence_number), 
	FOREIGN KEY(case_id) REFERENCES case_record (id)
);

CREATE INDEX ix_evidence_item_case_id ON evidence_item (case_id);

CREATE TABLE live_heartbeat (
	id INTEGER NOT NULL, 
	device_id INTEGER NOT NULL, 
	received_at DATETIME NOT NULL, 
	sent_at DATETIME, 
	clock_offset_s FLOAT, 
	queue_depth INTEGER, 
	uptime_s FLOAT, 
	agent_version VARCHAR(32), 
	status JSON NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(device_id) REFERENCES live_device (id)
);

CREATE INDEX ix_live_heartbeat_device_id ON live_heartbeat (device_id);

CREATE INDEX ix_live_heartbeat_received_at ON live_heartbeat (received_at);

CREATE TABLE live_ingest_batch (
	id INTEGER NOT NULL, 
	device_id INTEGER NOT NULL, 
	batch_id VARCHAR(64), 
	kind VARCHAR(16) NOT NULL, 
	schema_version INTEGER NOT NULL, 
	received_at DATETIME NOT NULL, 
	records INTEGER NOT NULL, 
	accepted INTEGER NOT NULL, 
	duplicates INTEGER NOT NULL, 
	rejected INTEGER NOT NULL, 
	processing_ms FLOAT, 
	max_latency_ms FLOAT, 
	seq_first BIGINT, 
	seq_last BIGINT, 
	seq_gaps INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(device_id) REFERENCES live_device (id)
);

CREATE INDEX ix_live_ingest_batch_batch_id ON live_ingest_batch (batch_id);

CREATE INDEX ix_live_ingest_batch_device_id ON live_ingest_batch (device_id);

CREATE INDEX ix_live_ingest_batch_received_at ON live_ingest_batch (received_at);

CREATE TABLE live_raw_record (
	id INTEGER NOT NULL, 
	device_id INTEGER NOT NULL, 
	batch_id VARCHAR(64), 
	event_id VARCHAR(64), 
	received_at DATETIME NOT NULL, 
	payload TEXT NOT NULL, 
	sha256 VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(device_id) REFERENCES live_device (id)
);

CREATE INDEX ix_live_raw_record_received_at ON live_raw_record (received_at);

CREATE INDEX ix_live_raw_record_batch_id ON live_raw_record (batch_id);

CREATE INDEX ix_live_raw_record_event_id ON live_raw_record (event_id);

CREATE INDEX ix_live_raw_record_device_id ON live_raw_record (device_id);

CREATE TABLE live_spectrum_sweep (
	id INTEGER NOT NULL, 
	device_id INTEGER NOT NULL, 
	observed_at DATETIME NOT NULL, 
	f_start_hz FLOAT NOT NULL, 
	f_stop_hz FLOAT NOT NULL, 
	bin_hz FLOAT NOT NULL, 
	power_db JSON NOT NULL, 
	noise_floor_db FLOAT NOT NULL, 
	occupancy FLOAT NOT NULL, 
	peak_hz FLOAT NOT NULL, 
	peak_db FLOAT NOT NULL, 
	band_power_db JSON NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(device_id) REFERENCES live_device (id)
);

CREATE INDEX ix_live_spectrum_sweep_device_id ON live_spectrum_sweep (device_id);

CREATE INDEX ix_live_spectrum_sweep_observed_at ON live_spectrum_sweep (observed_at);

CREATE TABLE signal_capture (
	id INTEGER NOT NULL, 
	label VARCHAR(128) NOT NULL, 
	file_uri VARCHAR(512) NOT NULL, 
	hash_sha256 VARCHAR(64) NOT NULL, 
	sample_rate_hz FLOAT NOT NULL, 
	center_frequency_hz FLOAT NOT NULL, 
	bandwidth_hz FLOAT NOT NULL, 
	sample_format VARCHAR(16) NOT NULL, 
	num_samples INTEGER NOT NULL, 
	receiver VARCHAR(128) NOT NULL, 
	gain_db FLOAT, 
	calibration_date VARCHAR(32), 
	acquired_at DATETIME NOT NULL, 
	data_status VARCHAR(20) NOT NULL, 
	ground_truth JSON NOT NULL, 
	source_id INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(source_id) REFERENCES network_source (id)
);

CREATE TABLE analysis_run (
	id INTEGER NOT NULL, 
	capture_id INTEGER, 
	algorithm VARCHAR(64) NOT NULL, 
	version VARCHAR(16) NOT NULL, 
	parameters_json JSON NOT NULL, 
	summary_json JSON NOT NULL, 
	started_at DATETIME NOT NULL, 
	completed_at DATETIME, 
	created_by VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(capture_id) REFERENCES signal_capture (id)
);

CREATE TABLE cell (
	id INTEGER NOT NULL, 
	site_id INTEGER NOT NULL, 
	rat VARCHAR(4) NOT NULL, 
	mcc VARCHAR(3) NOT NULL, 
	mnc VARCHAR(3) NOT NULL, 
	lac_tac INTEGER NOT NULL, 
	cell_identity BIGINT NOT NULL, 
	node_id INTEGER, 
	local_cell_id INTEGER, 
	pci INTEGER, 
	band VARCHAR(16) NOT NULL, 
	arfcn INTEGER, 
	dl_freq_mhz FLOAT, 
	bandwidth_mhz FLOAT, 
	azimuth_deg FLOAT, 
	tx_power_dbm FLOAT, 
	data_status VARCHAR(20) NOT NULL, 
	last_updated DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_global_cell UNIQUE (mcc, mnc, rat, cell_identity), 
	FOREIGN KEY(site_id) REFERENCES cell_site (id)
);

CREATE INDEX ix_cell_site_id ON cell (site_id);

CREATE TABLE custody_event (
	id INTEGER NOT NULL, 
	evidence_id INTEGER NOT NULL, 
	actor VARCHAR(64) NOT NULL, 
	action VARCHAR(32) NOT NULL, 
	timestamp_utc DATETIME NOT NULL, 
	notes TEXT NOT NULL, 
	hash_at_event VARCHAR(64), 
	previous_event_hash VARCHAR(64) NOT NULL, 
	event_hash VARCHAR(64) NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(evidence_id) REFERENCES evidence_item (id)
);

CREATE INDEX ix_custody_event_evidence_id ON custody_event (evidence_id);

CREATE TABLE field_session (
	id INTEGER NOT NULL, 
	name VARCHAR(128) NOT NULL, 
	device_id INTEGER NOT NULL, 
	mode VARCHAR(16) NOT NULL, 
	test_area VARCHAR(255) NOT NULL, 
	config JSON NOT NULL, 
	authorization_ref VARCHAR(255) NOT NULL, 
	notes TEXT NOT NULL, 
	created_by VARCHAR(64) NOT NULL, 
	started_at DATETIME NOT NULL, 
	ended_at DATETIME, 
	case_id INTEGER, 
	evidence_id INTEGER, 
	last_export_sha256 VARCHAR(64), 
	PRIMARY KEY (id), 
	FOREIGN KEY(device_id) REFERENCES live_device (id), 
	FOREIGN KEY(case_id) REFERENCES case_record (id), 
	FOREIGN KEY(evidence_id) REFERENCES evidence_item (id)
);

CREATE INDEX ix_field_session_device_id ON field_session (device_id);

CREATE TABLE live_rejected_record (
	id INTEGER NOT NULL, 
	device_id INTEGER NOT NULL, 
	batch_id VARCHAR(64), 
	event_id VARCHAR(64), 
	received_at DATETIME NOT NULL, 
	reason VARCHAR(255) NOT NULL, 
	raw_record_id INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(device_id) REFERENCES live_device (id), 
	FOREIGN KEY(raw_record_id) REFERENCES live_raw_record (id)
);

CREATE INDEX ix_live_rejected_record_received_at ON live_rejected_record (received_at);

CREATE INDEX ix_live_rejected_record_device_id ON live_rejected_record (device_id);

CREATE TABLE live_cell_observation (
	id INTEGER NOT NULL, 
	device_id INTEGER NOT NULL, 
	observed_at DATETIME NOT NULL, 
	received_at DATETIME NOT NULL, 
	rat VARCHAR(4) NOT NULL, 
	mcc VARCHAR(3), 
	mnc VARCHAR(3), 
	lac_tac INTEGER, 
	cell_identity BIGINT, 
	pci INTEGER, 
	arfcn INTEGER, 
	registered BOOLEAN NOT NULL, 
	rsrp FLOAT, 
	rsrq FLOAT, 
	sinr FLOAT, 
	rssi FLOAT, 
	probe_lat FLOAT, 
	probe_lon FLOAT, 
	probe_accuracy_m FLOAT, 
	matched_cell_id INTEGER, 
	match_source VARCHAR(16), 
	event_id VARCHAR(64), 
	seq BIGINT, 
	schema_version INTEGER, 
	batch_id VARCHAR(64), 
	measurement_source VARCHAR(16), 
	location_source VARCHAR(16), 
	location_age_s FLOAT, 
	validation_status VARCHAR(16), 
	validation_warnings JSON, 
	ingest_latency_ms FLOAT, 
	raw_record_id INTEGER, 
	transition VARCHAR(32), 
	PRIMARY KEY (id), 
	FOREIGN KEY(device_id) REFERENCES live_device (id), 
	FOREIGN KEY(matched_cell_id) REFERENCES cell (id), 
	UNIQUE (event_id), 
	FOREIGN KEY(raw_record_id) REFERENCES live_raw_record (id)
);

CREATE INDEX ix_live_cell_observation_observed_at ON live_cell_observation (observed_at);

CREATE INDEX ix_live_cell_observation_batch_id ON live_cell_observation (batch_id);

CREATE INDEX ix_live_cell_observation_device_id ON live_cell_observation (device_id);

CREATE TABLE measurement (
	id INTEGER NOT NULL, 
	cell_id INTEGER NOT NULL, 
	metric VARCHAR(16) NOT NULL, 
	value FLOAT, 
	missing_reason VARCHAR(128), 
	unit VARCHAR(8) NOT NULL, 
	observed_at DATETIME NOT NULL, 
	method VARCHAR(128) NOT NULL, 
	calibration_ref VARCHAR(128), 
	uncertainty FLOAT, 
	data_status VARCHAR(20) NOT NULL, 
	source_id INTEGER NOT NULL, 
	probe_lat FLOAT, 
	probe_lon FLOAT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(cell_id) REFERENCES cell (id), 
	FOREIGN KEY(source_id) REFERENCES network_source (id)
);

CREATE INDEX ix_measurement_cell_id ON measurement (cell_id);

CREATE INDEX ix_measurement_observed_at ON measurement (observed_at);

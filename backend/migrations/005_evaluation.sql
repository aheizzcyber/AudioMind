CREATE TABLE IF NOT EXISTS evaluation_runs (
  id CHAR(36) PRIMARY KEY,
  owner_id CHAR(36) NOT NULL,
  dataset_id VARCHAR(64) NOT NULL,
  dataset_hash CHAR(64) NOT NULL,
  snapshot JSON NOT NULL,
  experiment_config JSON NOT NULL,
  result_summary JSON NULL,
  report_storage_key VARCHAR(1024) NULL,
  state VARCHAR(32) NOT NULL,
  error_code VARCHAR(64) NULL,
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL,
  finished_at DATETIME(6) NULL,
  INDEX ix_evaluation_owner_created(owner_id, created_at),
  INDEX ix_evaluation_state_updated(state, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- T04.5 批次状态与补偿记录；仅由受控迁移执行。
CREATE TABLE IF NOT EXISTS import_runs (
  import_run_id CHAR(36) PRIMARY KEY,
  status ENUM('planned','mysql_staged','vectors_generated','milvus_written','verified','candidate_active','compensating','rolled_back','rollback_failed') NOT NULL,
  collection_name VARCHAR(128) NOT NULL,
  parent_count INT NOT NULL DEFAULT 0,
  child_count INT NOT NULL DEFAULT 0,
  error_code VARCHAR(64) NULL,
  error_summary TEXT NULL,
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS import_run_items (
  import_run_id CHAR(36) NOT NULL,
  document_id CHAR(36) NOT NULL,
  version_id CHAR(36) NOT NULL,
  parent_chunk_ids JSON NOT NULL,
  child_chunk_ids JSON NOT NULL,
  status VARCHAR(32) NOT NULL,
  created_at DATETIME(6) NOT NULL,
  PRIMARY KEY (import_run_id, document_id, version_id),
  CONSTRAINT fk_import_items_run FOREIGN KEY (import_run_id) REFERENCES import_runs(import_run_id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

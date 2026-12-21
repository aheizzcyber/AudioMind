-- T04.2 逻辑迁移草案；须由受控迁移工具在 AudioMind MySQL 执行，当前未执行。
CREATE TABLE IF NOT EXISTS documents (
  id CHAR(36) PRIMARY KEY, source_id VARCHAR(64) NOT NULL, canonical_locator VARCHAR(2048) NOT NULL,
  locator_hash CHAR(64) NOT NULL, category VARCHAR(32) NOT NULL, subcategory VARCHAR(64) NOT NULL,
  active_version_id CHAR(36) NULL, deleted_at DATETIME(6) NULL, created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL, UNIQUE KEY uq_documents_locator (source_id, locator_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS document_versions (
  id CHAR(36) PRIMARY KEY, document_id CHAR(36) NOT NULL, version INT NOT NULL, title VARCHAR(512) NOT NULL,
  content LONGTEXT NOT NULL, language VARCHAR(16) NOT NULL, original_language VARCHAR(16) NOT NULL,
  raw_path VARCHAR(1024) NOT NULL, raw_hash CHAR(64) NOT NULL, content_hash CHAR(64) NOT NULL,
  source_url VARCHAR(2048) NULL, source_revision VARCHAR(128) NULL, source_locator JSON NOT NULL,
  license VARCHAR(100) NOT NULL, keywords JSON NOT NULL, translation_meta JSON NULL,
  state VARCHAR(32) NOT NULL, review_status ENUM('pending','approved','rejected') NOT NULL,
  review_by CHAR(36) NULL, reviewed_at DATETIME(6) NULL, review_note TEXT NULL,
  created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
  UNIQUE KEY uq_document_version (document_id, version), KEY ix_versions_document_state (document_id, state),
  CONSTRAINT fk_versions_document FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS parent_chunks (
  id CHAR(64) PRIMARY KEY, document_id CHAR(36) NOT NULL, version_id CHAR(36) NOT NULL,
  parent_index INT NOT NULL, content MEDIUMTEXT NOT NULL, section_path VARCHAR(1024) NOT NULL,
  source_locator JSON NOT NULL, char_start INT NOT NULL, char_end INT NOT NULL, content_hash CHAR(64) NOT NULL,
  split_config_hash CHAR(64) NOT NULL, created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
  UNIQUE KEY uq_parent_split (version_id, parent_index, split_config_hash), KEY ix_parent_version (version_id),
  CONSTRAINT fk_parent_document FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

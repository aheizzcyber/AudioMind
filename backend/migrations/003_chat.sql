CREATE TABLE IF NOT EXISTS sessions (
  id CHAR(36) PRIMARY KEY, user_id CHAR(36) NOT NULL, title VARCHAR(255) NOT NULL DEFAULT '新会话',
  analysis_id CHAR(36) NULL, status ENUM('active','deleted') NOT NULL DEFAULT 'active',
  created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
  INDEX ix_sessions_user_updated (user_id, updated_at),
  CONSTRAINT fk_sessions_user FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE IF NOT EXISTS messages (
  id CHAR(36) PRIMARY KEY, session_id CHAR(36) NOT NULL, user_id CHAR(36) NOT NULL,
  sequence_no INT NOT NULL, role ENUM('user','assistant') NOT NULL, content LONGTEXT NOT NULL,
  answer_type VARCHAR(32) NULL, citations JSON NULL, trace_id CHAR(36) NULL,
  status ENUM('complete','failed','cancelled','running') NOT NULL DEFAULT 'complete',
  request_id CHAR(36) NULL, created_at DATETIME(6) NOT NULL, updated_at DATETIME(6) NOT NULL,
  UNIQUE KEY uq_message_request (user_id, request_id), INDEX ix_messages_session (session_id, sequence_no),
  CONSTRAINT fk_messages_session FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE,
  CONSTRAINT fk_messages_user FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

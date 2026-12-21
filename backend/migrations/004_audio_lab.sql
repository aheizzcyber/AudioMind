CREATE TABLE IF NOT EXISTS audio_files (
  id CHAR(36) PRIMARY KEY,
  user_id CHAR(36) NOT NULL,
  original_name VARCHAR(255) NOT NULL,
  state ENUM('uploading','ready','deleting','deleted') NOT NULL,
  metadata JSON NULL,
  sha256 CHAR(64) NULL,
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL,
  INDEX ix_audio_owner (user_id,state,created_at),
  INDEX ix_audio_cleanup (state,updated_at),
  CONSTRAINT fk_audio_file_owner FOREIGN KEY(user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS audio_analysis (
  id CHAR(36) PRIMARY KEY,
  job_id CHAR(36) NOT NULL UNIQUE,
  audio_id CHAR(36) NOT NULL,
  user_id CHAR(36) NOT NULL,
  request_id CHAR(36) NOT NULL,
  params JSON NOT NULL,
  status ENUM('queued','running','success','failed','deleted') NOT NULL,
  result JSON NULL,
  artifacts JSON NULL,
  error_code VARCHAR(64) NULL,
  worker_token CHAR(36) NULL,
  created_at DATETIME(6) NOT NULL,
  updated_at DATETIME(6) NOT NULL,
  UNIQUE KEY uq_audio_request (user_id,request_id),
  INDEX ix_audio_jobs (status,created_at),
  INDEX ix_analysis_owner (user_id,status,created_at),
  CONSTRAINT fk_analysis_file FOREIGN KEY(audio_id) REFERENCES audio_files(id),
  CONSTRAINT fk_analysis_owner FOREIGN KEY(user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

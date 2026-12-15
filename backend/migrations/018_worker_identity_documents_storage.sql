USE workconnect;

CREATE TABLE IF NOT EXISTS worker_identity_documents (
  user_id BIGINT UNSIGNED NOT NULL,
  document_path VARCHAR(255) NOT NULL,
  mime_type VARCHAR(32) NOT NULL,
  document_data MEDIUMBLOB NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id),
  UNIQUE KEY uq_worker_identity_documents_path (document_path),
  CONSTRAINT fk_worker_identity_documents_worker
    FOREIGN KEY (user_id) REFERENCES worker_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

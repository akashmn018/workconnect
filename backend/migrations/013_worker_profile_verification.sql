USE workconnect;

ALTER TABLE users
  ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT FALSE AFTER account_type;

ALTER TABLE worker_profiles
  ADD COLUMN verification_status ENUM('not_verified', 'pending', 'verified')
    NOT NULL DEFAULT 'not_verified',
  ADD COLUMN verification_document_path VARCHAR(255) NULL,
  ADD COLUMN verification_rejection_reason VARCHAR(1000) NULL,
  ADD COLUMN verification_submitted_at TIMESTAMP NULL DEFAULT NULL,
  ADD COLUMN verification_reviewed_by BIGINT UNSIGNED NULL,
  ADD COLUMN verification_reviewed_at TIMESTAMP NULL DEFAULT NULL,
  ADD KEY idx_worker_verification_queue
    (verification_status, verification_submitted_at),
  ADD CONSTRAINT fk_worker_verification_reviewer
    FOREIGN KEY (verification_reviewed_by)
    REFERENCES users (user_id)
    ON DELETE RESTRICT;

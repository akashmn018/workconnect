USE workconnect;

CREATE TABLE IF NOT EXISTS job_arrival_verifications (
  application_id BIGINT UNSIGNED NOT NULL,
  code_salt BINARY(32) NOT NULL,
  code_expires_at DATETIME NOT NULL,
  failed_attempts TINYINT UNSIGNED NOT NULL DEFAULT 0,
  locked_until DATETIME NULL DEFAULT NULL,
  verified_at DATETIME NULL DEFAULT NULL,
  verified_by BIGINT UNSIGNED NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (application_id),
  KEY idx_job_arrival_verifications_expiry (code_expires_at),
  CONSTRAINT fk_job_arrival_verifications_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_job_arrival_verifications_employer
    FOREIGN KEY (verified_by) REFERENCES employer_profiles (user_id)
    ON DELETE RESTRICT
) ENGINE=InnoDB;

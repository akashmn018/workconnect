USE workconnect;

ALTER TABLE applications
  ADD COLUMN arrival_status ENUM('not_arrived', 'arrived')
    NOT NULL DEFAULT 'not_arrived',
  ADD COLUMN arrived_at TIMESTAMP NULL DEFAULT NULL,
  ADD CONSTRAINT chk_applications_arrival_state
    CHECK (
      (arrival_status = 'not_arrived' AND arrived_at IS NULL)
      OR (arrival_status = 'arrived' AND arrived_at IS NOT NULL)
    );

CREATE TABLE IF NOT EXISTS arrival_notifications (
  application_id BIGINT UNSIGNED NOT NULL,
  employer_user_id BIGINT UNSIGNED NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (application_id),
  KEY idx_arrival_notifications_employer_created
    (employer_user_id, created_at),
  CONSTRAINT fk_arrival_notifications_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_arrival_notifications_employer
    FOREIGN KEY (employer_user_id) REFERENCES employer_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

USE workconnect;

ALTER TABLE applications
  ADD COLUMN work_status ENUM(
    'not_started',
    'in_progress',
    'completion_pending_verification'
  ) NOT NULL DEFAULT 'not_started',
  ADD COLUMN work_started_at TIMESTAMP NULL DEFAULT NULL,
  ADD COLUMN completion_requested_at TIMESTAMP NULL DEFAULT NULL,
  ADD CONSTRAINT chk_applications_work_state
    CHECK (
      (
        work_status = 'not_started'
        AND work_started_at IS NULL
        AND completion_requested_at IS NULL
      )
      OR (
        work_status = 'in_progress'
        AND work_started_at IS NOT NULL
        AND completion_requested_at IS NULL
      )
      OR (
        work_status = 'completion_pending_verification'
        AND work_started_at IS NOT NULL
        AND completion_requested_at IS NOT NULL
      )
    ),
  ADD CONSTRAINT chk_applications_work_requires_arrival
    CHECK (work_status = 'not_started' OR arrival_status = 'arrived'),
  ADD CONSTRAINT chk_applications_work_requires_hired
    CHECK (work_status = 'not_started' OR status = 'hired');

CREATE TABLE IF NOT EXISTS completion_notifications (
  application_id BIGINT UNSIGNED NOT NULL,
  employer_user_id BIGINT UNSIGNED NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (application_id),
  KEY idx_completion_notifications_employer_created
    (employer_user_id, created_at),
  CONSTRAINT fk_completion_notifications_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_completion_notifications_employer
    FOREIGN KEY (employer_user_id) REFERENCES employer_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

USE workconnect;

ALTER TABLE applications
  DROP CHECK chk_applications_work_state,
  MODIFY COLUMN work_status ENUM(
    'not_started',
    'in_progress',
    'completion_pending_verification',
    'completed'
  ) NOT NULL DEFAULT 'not_started',
  ADD COLUMN work_verified_at TIMESTAMP NULL DEFAULT NULL,
  ADD CONSTRAINT chk_applications_work_state
    CHECK (
      (
        work_status = 'not_started'
        AND work_started_at IS NULL
        AND completion_requested_at IS NULL
        AND work_verified_at IS NULL
      )
      OR (
        work_status = 'in_progress'
        AND work_started_at IS NOT NULL
        AND completion_requested_at IS NULL
        AND work_verified_at IS NULL
      )
      OR (
        work_status = 'completion_pending_verification'
        AND work_started_at IS NOT NULL
        AND completion_requested_at IS NOT NULL
        AND work_verified_at IS NULL
      )
      OR (
        work_status = 'completed'
        AND work_started_at IS NOT NULL
        AND completion_requested_at IS NOT NULL
        AND work_verified_at IS NOT NULL
      )
    );

CREATE TABLE IF NOT EXISTS work_completion_problems (
  application_id BIGINT UNSIGNED NOT NULL,
  employer_user_id BIGINT UNSIGNED NOT NULL,
  details VARCHAR(2000) NOT NULL,
  reported_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (application_id),
  CONSTRAINT fk_work_completion_problems_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_work_completion_problems_employer
    FOREIGN KEY (employer_user_id) REFERENCES employer_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS worker_notifications (
  notification_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  application_id BIGINT UNSIGNED NOT NULL,
  worker_user_id BIGINT UNSIGNED NOT NULL,
  notification_type ENUM('work_verified', 'completion_problem_reported')
    NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (notification_id),
  UNIQUE KEY uq_worker_notifications_application_type
    (application_id, notification_type),
  KEY idx_worker_notifications_worker_created (worker_user_id, created_at),
  CONSTRAINT fk_worker_notifications_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_worker_notifications_worker
    FOREIGN KEY (worker_user_id) REFERENCES worker_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE DATABASE IF NOT EXISTS workconnect
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE workconnect;

CREATE TABLE IF NOT EXISTS users (
  user_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  name VARCHAR(120) NOT NULL,
  email VARCHAR(254) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  account_type ENUM('worker', 'employer') NOT NULL,
  is_admin BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id),
  UNIQUE KEY uq_users_id_account_type (user_id, account_type),
  UNIQUE KEY uq_users_email (email)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS worker_profiles (
  user_id BIGINT UNSIGNED NOT NULL,
  account_type ENUM('worker', 'employer') NOT NULL DEFAULT 'worker',
  location VARCHAR(150) NULL,
  skills TEXT NULL,
  experience_years TINYINT UNSIGNED NULL,
  contact_visible BOOLEAN NOT NULL DEFAULT FALSE,
  profile_photo_path VARCHAR(255) NULL,
  verification_status ENUM('not_verified', 'pending', 'verified')
    NOT NULL DEFAULT 'not_verified',
  verification_document_path VARCHAR(255) NULL,
  verification_rejection_reason VARCHAR(1000) NULL,
  verification_submitted_at TIMESTAMP NULL DEFAULT NULL,
  verification_reviewed_by BIGINT UNSIGNED NULL,
  verification_reviewed_at TIMESTAMP NULL DEFAULT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id),
  CONSTRAINT chk_worker_profiles_account_type
    CHECK (account_type = 'worker'),
  CONSTRAINT chk_worker_profiles_experience_years
    CHECK (experience_years IS NULL OR experience_years <= 60),
  CONSTRAINT fk_worker_profiles_user_type
    FOREIGN KEY (user_id, account_type)
    REFERENCES users (user_id, account_type)
    ON DELETE CASCADE,
  KEY idx_worker_verification_queue
    (verification_status, verification_submitted_at),
  CONSTRAINT fk_worker_verification_reviewer
    FOREIGN KEY (verification_reviewed_by)
    REFERENCES users (user_id)
    ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS worker_profile_photos (
  user_id BIGINT UNSIGNED NOT NULL,
  photo_path VARCHAR(255) NOT NULL,
  mime_type VARCHAR(32) NOT NULL,
  photo_data MEDIUMBLOB NOT NULL,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id),
  CONSTRAINT fk_worker_profile_photos_worker
    FOREIGN KEY (user_id) REFERENCES worker_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS employer_profiles (
  user_id BIGINT UNSIGNED NOT NULL,
  account_type ENUM('worker', 'employer') NOT NULL DEFAULT 'employer',
  organization_name VARCHAR(150) NULL,
  location VARCHAR(150) NULL,
  phone_number VARCHAR(16) NULL,
  phone_verified_at TIMESTAMP NULL DEFAULT NULL,
  phone_verification_requested_at TIMESTAMP NULL DEFAULT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id),
  CONSTRAINT chk_employer_profiles_account_type
    CHECK (account_type = 'employer'),
  CONSTRAINT fk_employer_profiles_user_type
    FOREIGN KEY (user_id, account_type)
    REFERENCES users (user_id, account_type)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS jobs (
  job_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  employer_user_id BIGINT UNSIGNED NOT NULL,
  title VARCHAR(100) NOT NULL,
  category VARCHAR(80) NULL,
  description TEXT NOT NULL,
  required_skills VARCHAR(250) NOT NULL,
  daily_wage DECIMAL(10, 2) NOT NULL,
  working_hours VARCHAR(80) NOT NULL,
  location VARCHAR(150) NOT NULL,
  deadline DATE NOT NULL,
  work_address VARCHAR(255) NULL,
  latitude DECIMAL(10, 7) NULL,
  longitude DECIMAL(10, 7) NULL,
  status ENUM('active', 'closed', 'filled') NOT NULL DEFAULT 'active',
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (job_id),
  KEY idx_jobs_employer (employer_user_id),
  KEY idx_jobs_search (status, location, deadline),
  CONSTRAINT chk_jobs_daily_wage_positive
    CHECK (daily_wage > 0),
  CONSTRAINT chk_jobs_latitude_range
    CHECK (latitude IS NULL OR latitude BETWEEN -90 AND 90),
  CONSTRAINT chk_jobs_longitude_range
    CHECK (longitude IS NULL OR longitude BETWEEN -180 AND 180),
  CONSTRAINT chk_jobs_coordinate_pair
    CHECK (
      (latitude IS NULL AND longitude IS NULL)
      OR (latitude IS NOT NULL AND longitude IS NOT NULL)
    ),
  CONSTRAINT fk_jobs_employer
    FOREIGN KEY (employer_user_id) REFERENCES employer_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS applications (
  application_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  job_id BIGINT UNSIGNED NOT NULL,
  worker_user_id BIGINT UNSIGNED NOT NULL,
  status ENUM('pending', 'shortlisted', 'rejected', 'hired', 'withdrawn')
    NOT NULL DEFAULT 'pending',
  arrival_status ENUM('not_arrived', 'arrived')
    NOT NULL DEFAULT 'not_arrived',
  arrived_at TIMESTAMP NULL DEFAULT NULL,
  work_status ENUM(
    'not_started',
    'in_progress',
    'completion_pending_verification',
    'completed'
  ) NOT NULL DEFAULT 'not_started',
  work_started_at TIMESTAMP NULL DEFAULT NULL,
  completion_requested_at TIMESTAMP NULL DEFAULT NULL,
  work_verified_at TIMESTAMP NULL DEFAULT NULL,
  applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (application_id),
  UNIQUE KEY uq_applications_job_worker (job_id, worker_user_id),
  KEY idx_applications_worker_date (worker_user_id, applied_at),
  CONSTRAINT chk_applications_arrival_state
    CHECK (
      (arrival_status = 'not_arrived' AND arrived_at IS NULL)
      OR (arrival_status = 'arrived' AND arrived_at IS NOT NULL)
    ),
  CONSTRAINT chk_applications_work_state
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
    ),
  CONSTRAINT chk_applications_work_requires_arrival
    CHECK (work_status = 'not_started' OR arrival_status = 'arrived'),
  CONSTRAINT chk_applications_work_requires_hired
    CHECK (work_status = 'not_started' OR status = 'hired'),
  CONSTRAINT fk_applications_job
    FOREIGN KEY (job_id) REFERENCES jobs (job_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_applications_worker
    FOREIGN KEY (worker_user_id) REFERENCES worker_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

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
  notification_type ENUM(
    'hired', 'work_verified', 'completion_problem_reported'
  )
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

CREATE TABLE IF NOT EXISTS push_subscriptions (
  subscription_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id BIGINT UNSIGNED NOT NULL,
  endpoint_hash BINARY(32) NOT NULL,
  endpoint TEXT NOT NULL,
  p256dh VARCHAR(128) NOT NULL,
  auth VARCHAR(64) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (subscription_id),
  UNIQUE KEY uq_push_subscriptions_endpoint_hash (endpoint_hash),
  KEY idx_push_subscriptions_user (user_id),
  CONSTRAINT fk_push_subscriptions_user
    FOREIGN KEY (user_id) REFERENCES users (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS notifications (
  notification_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id BIGINT UNSIGNED NOT NULL,
  application_id BIGINT UNSIGNED NOT NULL,
  notification_type ENUM('application_received', 'application_status_changed')
    NOT NULL,
  title VARCHAR(120) NOT NULL,
  body VARCHAR(500) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  read_at TIMESTAMP NULL DEFAULT NULL,
  PRIMARY KEY (notification_id),
  KEY idx_notifications_user_read_created (user_id, read_at, created_at),
  KEY idx_notifications_application (application_id),
  CONSTRAINT fk_notifications_user
    FOREIGN KEY (user_id) REFERENCES users (user_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_notifications_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS work_payments (
  payment_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  application_id BIGINT UNSIGNED NOT NULL,
  employer_user_id BIGINT UNSIGNED NOT NULL,
  worker_user_id BIGINT UNSIGNED NOT NULL,
  amount DECIMAL(10, 2) NOT NULL,
  currency CHAR(3) NOT NULL DEFAULT 'INR',
  payment_method ENUM('cash', 'razorpay') NULL DEFAULT NULL,
  status ENUM(
    'due',
    'initializing',
    'pending',
    'awaiting_worker_confirmation',
    'completed'
  ) NOT NULL DEFAULT 'due',
  gateway_order_id VARCHAR(64) NULL DEFAULT NULL,
  transaction_id VARCHAR(80) NULL DEFAULT NULL,
  employer_marked_paid_at TIMESTAMP NULL DEFAULT NULL,
  worker_confirmed_at TIMESTAMP NULL DEFAULT NULL,
  paid_at TIMESTAMP NULL DEFAULT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (payment_id),
  UNIQUE KEY uq_work_payments_application (application_id),
  UNIQUE KEY uq_work_payments_gateway_order (gateway_order_id),
  UNIQUE KEY uq_work_payments_transaction (transaction_id),
  KEY idx_work_payments_worker_status (worker_user_id, status, paid_at),
  KEY idx_work_payments_employer_status (employer_user_id, status, paid_at),
  CONSTRAINT chk_work_payments_amount_positive
    CHECK (amount > 0),
  CONSTRAINT chk_work_payments_currency_inr
    CHECK (currency = 'INR'),
  CONSTRAINT chk_work_payments_state
    CHECK (
      (
        status = 'due'
        AND payment_method IS NULL
        AND gateway_order_id IS NULL
        AND transaction_id IS NULL
        AND employer_marked_paid_at IS NULL
        AND worker_confirmed_at IS NULL
        AND paid_at IS NULL
      )
      OR (
        status = 'initializing'
        AND payment_method = 'razorpay'
        AND gateway_order_id IS NULL
        AND transaction_id IS NULL
        AND employer_marked_paid_at IS NULL
        AND worker_confirmed_at IS NULL
        AND paid_at IS NULL
      )
      OR (
        status = 'pending'
        AND payment_method = 'razorpay'
        AND gateway_order_id IS NOT NULL
        AND transaction_id IS NULL
        AND employer_marked_paid_at IS NULL
        AND worker_confirmed_at IS NULL
        AND paid_at IS NULL
      )
      OR (
        status = 'awaiting_worker_confirmation'
        AND payment_method = 'cash'
        AND gateway_order_id IS NULL
        AND transaction_id IS NOT NULL
        AND employer_marked_paid_at IS NOT NULL
        AND worker_confirmed_at IS NULL
        AND paid_at IS NULL
      )
      OR (
        status = 'completed'
        AND payment_method IS NOT NULL
        AND transaction_id IS NOT NULL
        AND paid_at IS NOT NULL
        AND (
          (
            payment_method = 'cash'
            AND gateway_order_id IS NULL
            AND employer_marked_paid_at IS NOT NULL
            AND worker_confirmed_at IS NOT NULL
          )
          OR (
            payment_method = 'razorpay'
            AND gateway_order_id IS NOT NULL
            AND employer_marked_paid_at IS NULL
            AND worker_confirmed_at IS NULL
          )
        )
      )
    ),
  CONSTRAINT fk_work_payments_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_work_payments_employer
    FOREIGN KEY (employer_user_id) REFERENCES employer_profiles (user_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_work_payments_worker
    FOREIGN KEY (worker_user_id) REFERENCES worker_profiles (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS job_reviews (
  review_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  application_id BIGINT UNSIGNED NOT NULL,
  job_id BIGINT UNSIGNED NOT NULL,
  reviewer_user_id BIGINT UNSIGNED NOT NULL,
  reviewee_user_id BIGINT UNSIGNED NOT NULL,
  reviewer_role ENUM('worker', 'employer') NOT NULL,
  rating TINYINT UNSIGNED NOT NULL,
  feedback VARCHAR(2000) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (review_id),
  UNIQUE KEY uq_job_reviews_application_reviewer
    (application_id, reviewer_user_id),
  UNIQUE KEY uq_job_reviews_job_reviewer
    (job_id, reviewer_user_id),
  KEY idx_job_reviews_reviewee_role_created
    (reviewee_user_id, reviewer_role, created_at),
  CONSTRAINT chk_job_reviews_rating
    CHECK (rating BETWEEN 1 AND 5),
  CONSTRAINT chk_job_reviews_feedback
    CHECK (CHAR_LENGTH(TRIM(feedback)) BETWEEN 1 AND 2000),
  CONSTRAINT chk_job_reviews_distinct_users
    CHECK (reviewer_user_id <> reviewee_user_id),
  CONSTRAINT fk_job_reviews_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_job_reviews_job
    FOREIGN KEY (job_id) REFERENCES jobs (job_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_job_reviews_reviewer
    FOREIGN KEY (reviewer_user_id) REFERENCES users (user_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_job_reviews_reviewee
    FOREIGN KEY (reviewee_user_id) REFERENCES users (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS chat_messages (
  message_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  application_id BIGINT UNSIGNED NOT NULL,
  sender_user_id BIGINT UNSIGNED NOT NULL,
  recipient_user_id BIGINT UNSIGNED NOT NULL,
  body VARCHAR(4000) NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  read_at TIMESTAMP NULL DEFAULT NULL,
  PRIMARY KEY (message_id),
  KEY idx_chat_messages_conversation (application_id, message_id),
  KEY idx_chat_messages_unread (application_id, recipient_user_id, read_at),
  CONSTRAINT fk_chat_messages_application
    FOREIGN KEY (application_id) REFERENCES applications (application_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_chat_messages_sender
    FOREIGN KEY (sender_user_id) REFERENCES users (user_id)
    ON DELETE CASCADE,
  CONSTRAINT fk_chat_messages_recipient
    FOREIGN KEY (recipient_user_id) REFERENCES users (user_id)
    ON DELETE CASCADE
) ENGINE=InnoDB;

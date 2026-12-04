USE workconnect;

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

USE workconnect;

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

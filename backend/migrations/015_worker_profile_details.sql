USE workconnect;

ALTER TABLE worker_profiles
  ADD COLUMN experience_years TINYINT UNSIGNED NULL DEFAULT NULL,
  ADD COLUMN contact_visible BOOLEAN NOT NULL DEFAULT FALSE,
  ADD CONSTRAINT chk_worker_profiles_experience_years
    CHECK (experience_years IS NULL OR experience_years <= 60);

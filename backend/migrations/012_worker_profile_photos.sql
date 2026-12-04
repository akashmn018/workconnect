USE workconnect;

ALTER TABLE worker_profiles
  ADD COLUMN profile_photo_path VARCHAR(255) NULL AFTER skills;

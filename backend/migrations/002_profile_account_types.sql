USE workconnect;

ALTER TABLE users
  ADD UNIQUE KEY uq_users_id_account_type (user_id, account_type);

ALTER TABLE worker_profiles
  ADD COLUMN account_type ENUM('worker', 'employer') NOT NULL DEFAULT 'worker' AFTER user_id,
  ADD CONSTRAINT chk_worker_profiles_account_type
    CHECK (account_type = 'worker'),
  DROP FOREIGN KEY fk_worker_profiles_user,
  ADD CONSTRAINT fk_worker_profiles_user_type
    FOREIGN KEY (user_id, account_type)
    REFERENCES users (user_id, account_type)
    ON DELETE CASCADE;

ALTER TABLE employer_profiles
  ADD COLUMN account_type ENUM('worker', 'employer') NOT NULL DEFAULT 'employer' AFTER user_id,
  ADD CONSTRAINT chk_employer_profiles_account_type
    CHECK (account_type = 'employer'),
  DROP FOREIGN KEY fk_employer_profiles_user,
  ADD CONSTRAINT fk_employer_profiles_user_type
    FOREIGN KEY (user_id, account_type)
    REFERENCES users (user_id, account_type)
    ON DELETE CASCADE;

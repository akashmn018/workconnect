USE workconnect;

ALTER TABLE employer_profiles
  ADD COLUMN phone_number VARCHAR(16) NULL,
  ADD COLUMN phone_verified_at TIMESTAMP NULL DEFAULT NULL,
  ADD COLUMN phone_verification_requested_at TIMESTAMP NULL DEFAULT NULL;

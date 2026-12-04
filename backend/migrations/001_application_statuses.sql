USE workconnect;

ALTER TABLE applications
  MODIFY status ENUM(
    'pending',
    'reviewing',
    'accepted',
    'rejected',
    'withdrawn',
    'shortlisted',
    'hired'
  ) NOT NULL DEFAULT 'pending';

UPDATE applications
SET status = CASE status
  WHEN 'reviewing' THEN 'shortlisted'
  WHEN 'accepted' THEN 'hired'
  ELSE status
END
WHERE status IN ('reviewing', 'accepted');

ALTER TABLE applications
  MODIFY status ENUM(
    'pending',
    'shortlisted',
    'rejected',
    'hired',
    'withdrawn'
  ) NOT NULL DEFAULT 'pending';

USE workconnect;

ALTER TABLE worker_notifications
  MODIFY COLUMN notification_type ENUM(
    'hired', 'work_verified', 'completion_problem_reported'
  ) NOT NULL;

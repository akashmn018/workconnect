USE workconnect;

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

INSERT INTO work_payments (
  application_id, employer_user_id, worker_user_id, amount
)
SELECT a.application_id, j.employer_user_id, a.worker_user_id, j.daily_wage
FROM applications AS a
JOIN jobs AS j ON j.job_id = a.job_id
WHERE a.status = 'hired'
  AND a.work_status = 'completed'
  AND NOT EXISTS (
    SELECT 1
    FROM work_payments AS existing_payment
    WHERE existing_payment.application_id = a.application_id
  );

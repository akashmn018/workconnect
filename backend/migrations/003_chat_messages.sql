USE workconnect;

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

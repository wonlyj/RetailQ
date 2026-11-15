-- ch07: append-only summaries and logical layer boundaries. Original messages stay intact.
SET NAMES utf8mb4;
ALTER TABLE conversations ADD COLUMN summary_upto_msg_id BIGINT UNSIGNED NULL COMMENT '摘要已覆盖的最后原文消息ID';
ALTER TABLE conversations ADD COLUMN layer1_from_msg_id BIGINT UNSIGNED NULL COMMENT '最近原文层第一轮用户消息ID';
CREATE TABLE conversation_summaries (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  conversation_id BIGINT UNSIGNED NOT NULL,
  segment_no INT UNSIGNED NOT NULL,
  from_msg_id BIGINT UNSIGNED NOT NULL,
  upto_msg_id BIGINT UNSIGNED NOT NULL,
  content TEXT NOT NULL,
  input_tokens_estimate INT UNSIGNED NOT NULL,
  output_tokens_estimate INT UNSIGNED NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uq_context_segment (conversation_id,segment_no),
  UNIQUE KEY uq_context_coverage (conversation_id,upto_msg_id),
  CONSTRAINT fk_context_conversation FOREIGN KEY (conversation_id) REFERENCES conversations(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='当前会话追加式摘要段';

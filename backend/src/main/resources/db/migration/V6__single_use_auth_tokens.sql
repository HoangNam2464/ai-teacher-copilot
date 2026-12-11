ALTER TABLE users ADD COLUMN reset_token_hash VARCHAR(64);
ALTER TABLE users ADD COLUMN verification_token_hash VARCHAR(64);

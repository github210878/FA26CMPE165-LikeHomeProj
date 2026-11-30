USE likehome_db;

-- The ownership key makes cross-user history associations impossible.
-- This index does not change any existing history row.
ALTER TABLE redeem_histories
    ADD UNIQUE KEY uq_redeem_history_owner (user_id, redeem_id);

CREATE TABLE wallet_redemption_requests (
    user_id INT NOT NULL,
    request_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    amount INT NOT NULL,
    redemption_id BIGINT NOT NULL,
    result_reward_points INT NOT NULL,
    result_wallet_balance DECIMAL(10, 2) NOT NULL,
    created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (user_id, request_id),
    CONSTRAINT uq_wallet_request_redemption UNIQUE (redemption_id),
    CONSTRAINT chk_wallet_request_amount CHECK (amount > 0),
    CONSTRAINT fk_wallet_request_history_owner
        FOREIGN KEY (user_id, redemption_id) REFERENCES redeem_histories (user_id, redeem_id)
        ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB;

CREATE DATABASE IF NOT EXISTS likehome_db;

USE likehome_db;

CREATE TABLE
    users (
        user_id INT AUTO_INCREMENT PRIMARY KEY,
        email VARCHAR(100) NOT NULL UNIQUE,
        password_hash VARCHAR(500) NOT NULL,
        full_name VARCHAR(100),
        phone VARCHAR(30),
        reward_points INT NOT NULL DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        status ENUM ('active', 'deleted') NOT NULL DEFAULT 'active',
        session_version INT NOT NULL DEFAULT 0
    );

CREATE TABLE
    hotels (
        hotel_id INT AUTO_INCREMENT PRIMARY KEY,
        hotel_token VARCHAR(255) NOT NULL UNIQUE,
        name VARCHAR(255) NOT NULL,
        description VARCHAR(5000),
        street VARCHAR(255),
        city VARCHAR(100),
        state VARCHAR(100),
        zip_code VARCHAR(20),
        country VARCHAR(100) DEFAULT 'USA',
        phone VARCHAR(100)
    );

CREATE TABLE
    room_types (
        room_type_id INT AUTO_INCREMENT PRIMARY KEY,
        hotel_id INT NOT NULL,
        type_name VARCHAR(100) NOT NULL,
        description VARCHAR(500),
        price_per_night DECIMAL(10, 2) NOT NULL,
        FOREIGN KEY (hotel_id) REFERENCES hotels (hotel_id) ON DELETE CASCADE ON UPDATE CASCADE
    );

CREATE TABLE
    reservations (
        reservation_id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        room_type_id INT NOT NULL,
        guest_full_name VARCHAR(100) NULL,
        guest_email VARCHAR(100) NULL,
        check_in_date DATE NOT NULL,
        check_out_date DATE NOT NULL,
        status ENUM ('confirmed', 'cancelled', 'completed') NOT NULL DEFAULT 'confirmed',
        total_price DECIMAL(10, 2) NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        booking_context JSON NULL,
        FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
        FOREIGN KEY (room_type_id) REFERENCES room_types (room_type_id) ON DELETE NO ACTION ON UPDATE CASCADE,
        CHECK (check_out_date > check_in_date)
    );

CREATE TABLE
    payments (
        payment_id INT AUTO_INCREMENT PRIMARY KEY,
        reservation_id INT NOT NULL,
        amount DECIMAL(10, 2) NOT NULL,
        payment_type ENUM ('booking', 'cancellation') NOT NULL,
        payment_status ENUM ('pending', 'paid', 'failed', 'refunded') NOT NULL DEFAULT 'pending',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (reservation_id) REFERENCES reservations (reservation_id) ON DELETE CASCADE ON UPDATE CASCADE
    );

CREATE TABLE
    reviews (
        review_id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        hotel_id INT NOT NULL,
        rate DECIMAL(2, 1) NOT NULL,
        comment VARCHAR(500),
        FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE RESTRICT ON UPDATE CASCADE,
        FOREIGN KEY (hotel_id) REFERENCES hotels (hotel_id) ON DELETE CASCADE ON UPDATE CASCADE,
        CHECK (
            rate >= 1
            AND rate <= 5
        )
    );

CREATE TABLE
    photos (
        photo_id INT AUTO_INCREMENT PRIMARY KEY,
        hotel_id INT NOT NULL,
        url VARCHAR(500) NOT NULL,
        description VARCHAR(500),
        FOREIGN KEY (hotel_id) REFERENCES hotels (hotel_id) ON DELETE CASCADE ON UPDATE CASCADE
    );

CREATE TABLE
    cache_hotels (
        property_token VARCHAR(255) PRIMARY KEY,
        name VARCHAR(255) NULL,
        price_per_night DECIMAL(10, 2),
        rating DECIMAL(3, 2),
        amenities JSON,
        hotel_class VARCHAR(50),
        overall_rating DECIMAL(3, 2),
        reviews INT,
        rate_per_night JSON,
        total_rate JSON,
        thumbnail TEXT,
        link TEXT,
        gps_coordinates JSON
    );

CREATE TABLE
    hotel_partners (
        partner_id INT AUTO_INCREMENT PRIMARY KEY,
        user_name VARCHAR(100) NOT NULL,
        hotel_token VARCHAR(255) NOT NULL,
        password_hash VARCHAR(500) NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        hotel_id INT NOT NULL,
        FOREIGN KEY (hotel_id) REFERENCES hotels (hotel_id) ON DELETE CASCADE ON UPDATE CASCADE
    );

CREATE TABLE
    user_balances (
        user_id INT PRIMARY KEY,
        balance DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
        FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE
    );

CREATE TABLE
    redeem_histories (
        redeem_id BIGINT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        reward_points_redeemed INT NOT NULL,
        redemption_type VARCHAR(32) NOT NULL DEFAULT 'wallet',
        payment_id INT NULL,
        reservation_id INT NULL,
        created_at TIMESTAMP(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
        CONSTRAINT fk_redeem_history_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
        CONSTRAINT fk_redeem_history_payment FOREIGN KEY (payment_id) REFERENCES payments (payment_id) ON DELETE SET NULL ON UPDATE CASCADE,
        CONSTRAINT fk_redeem_history_reservation FOREIGN KEY (reservation_id) REFERENCES reservations (reservation_id) ON DELETE SET NULL ON UPDATE CASCADE,
        CONSTRAINT chk_reward_points_redeemed CHECK (reward_points_redeemed > 0),
        INDEX idx_redeem_history_user_created (user_id, created_at),
        UNIQUE KEY uq_redeem_history_owner (user_id, redeem_id)
    );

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

CREATE TABLE IF NOT EXISTS shortlists (
                                          shortlist_id INT AUTO_INCREMENT PRIMARY KEY,
                                          user_id INT NOT NULL,
                                          property_token VARCHAR(255) NOT NULL,

    CONSTRAINT uq_shortlist_user_property
    UNIQUE (user_id, property_token),

    CONSTRAINT fk_shortlist_user
    FOREIGN KEY (user_id)
    REFERENCES users(user_id)
    ON DELETE CASCADE
    );

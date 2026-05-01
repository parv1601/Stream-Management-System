DROP TABLE IF EXISTS system_tick;
CREATE TABLE system_tick (
    id INT PRIMARY KEY,
    current_tick INT
);
INSERT INTO system_tick (id, current_tick) VALUES (1, 0);

DROP TABLE IF EXISTS query_repository;
CREATE TABLE query_repository (
    query_id VARCHAR(50) PRIMARY KEY,
    description VARCHAR(255),
    query_sql TEXT,
    frequency_sec INT,
    last_run INT
);


DROP TABLE IF EXISTS output_buffer;
CREATE TABLE output_buffer (
    id INT AUTO_INCREMENT PRIMARY KEY,
    query_id VARCHAR(50),
    ts INT,
    result TEXT
);

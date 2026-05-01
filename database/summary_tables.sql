-- Finalized Summary tables for incremental aggregation
DROP TABLE IF EXISTS summary_road_metrics;
CREATE TABLE summary_road_metrics (
    road_id VARCHAR(20),
    intersection_id VARCHAR(20),
    pkt_count INT DEFAULT 0,
    sum_speed FLOAT DEFAULT 0,
    max_speed FLOAT DEFAULT -1,
    min_speed FLOAT DEFAULT 9999,
    sum_occupancy FLOAT DEFAULT 0,
    max_occupancy FLOAT DEFAULT -1,
    min_occupancy FLOAT DEFAULT 9999,
    total_vehicles INT DEFAULT 0,
    last_updated_tick INT,
    PRIMARY KEY (road_id, intersection_id)
);

CREATE TABLE IF NOT EXISTS summary_event_counts (
    road_id VARCHAR(20),
    intersection_id VARCHAR(20),
    event_type VARCHAR(20),
    total_count INT DEFAULT 0,
    last_updated_tick INT,
    PRIMARY KEY (road_id, intersection_id, event_type)
);

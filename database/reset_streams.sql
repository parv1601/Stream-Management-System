TRUNCATE TABLE sensor_stream;
TRUNCATE TABLE event_stream;
TRUNCATE TABLE command_stream;

TRUNCATE TABLE output_buffer;
TRUNCATE TABLE summary_road_metrics;
TRUNCATE TABLE summary_event_counts;

UPDATE system_tick SET current_tick = 0 WHERE id = 1;

UPDATE query_repository SET last_run = 0;
UPDATE summary_updater_state SET last_processed_buffer_id = 0 WHERE id = 1;

import mysql.connector
import json
import time
import os

# Load DB config
config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'config.json')
with open(config_path, 'r') as f:
    config_file = json.load(f)
DB_CONFIG = config_file['database']

def update_summaries():
    print("[SummaryUpdater] Starting idempotent summary checkpoint loop...")
    last_run_cycle = -1
    
    while True:
        conn = None
        try:
            conn = mysql.connector.connect(**DB_CONFIG)
            cursor = conn.cursor(dictionary=True)

            # 1. Get current system tick
            cursor.execute("SELECT current_tick FROM system_tick WHERE id = 1")
            row = cursor.fetchone()
            current_tick = row['current_tick'] if row else 0

            # 2. Check if we reached a new 20-tick cycle
            current_cycle = current_tick // 20
            if current_tick > 0 and current_cycle > last_run_cycle:
                print(f"[SummaryUpdater] 20-tick boundary reached (Tick: {current_tick}). Verifying final output_buffer snapshots...")
                
                # Get the last processed buffer ID
                cursor.execute("SELECT last_processed_buffer_id FROM summary_updater_state WHERE id = 1")
                state_row = cursor.fetchone()
                last_buffer_id = state_row['last_processed_buffer_id'] if state_row else 0

                # output_buffer rows are already final cumulative aggregate snapshots.
                # This updater only checkpoints them into summary tables and never
                # increments again, so repeated processing is idempotent.
                cursor.execute("""
                    SELECT id, query_id, ts, result 
                    FROM output_buffer 
                    WHERE id > %s
                    ORDER BY id ASC
                """, (last_buffer_id,))
                
                new_entries = cursor.fetchall()
                max_id_processed = last_buffer_id
                
                for entry in new_entries:
                    qid = entry['query_id']
                    tick = entry['ts']
                    max_id_processed = entry['id']
                    try:
                        results = json.loads(entry['result'])
                        for m in results:
                            if qid == 'RD-SPEED-PKT':
                                print(f"[SummaryUpdater][{tick}][{qid}] Checkpointing final speed aggregate: {m}")
                                cursor.execute("""
                                    INSERT INTO summary_road_metrics (road_id, intersection_id, pkt_count, sum_speed, max_speed, min_speed, last_updated_tick)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                                    ON DUPLICATE KEY UPDATE
                                    pkt_count = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(pkt_count), pkt_count),
                                    sum_speed = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(sum_speed), sum_speed),
                                    max_speed = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(max_speed), max_speed),
                                    min_speed = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(min_speed), min_speed),
                                    last_updated_tick = GREATEST(COALESCE(last_updated_tick, -1), VALUES(last_updated_tick))
                                """, (m['road_id'], m['intersection_id'], m['c_pkt'], m['s_spd'], m['x_spd'], m['n_spd'], tick))
                            
                            elif qid == 'RD-OCC-PKT':
                                print(f"[SummaryUpdater][{tick}][{qid}] Checkpointing final occupancy aggregate: {m}")
                                cursor.execute("""
                                    INSERT INTO summary_road_metrics (road_id, intersection_id, pkt_count, sum_occupancy, max_occupancy, min_occupancy, last_updated_tick)
                                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                                    ON DUPLICATE KEY UPDATE
                                    pkt_count = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), GREATEST(COALESCE(pkt_count, 0), VALUES(pkt_count)), pkt_count),
                                    sum_occupancy = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(sum_occupancy), sum_occupancy),
                                    max_occupancy = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(max_occupancy), max_occupancy),
                                    min_occupancy = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(min_occupancy), min_occupancy),
                                    last_updated_tick = GREATEST(COALESCE(last_updated_tick, -1), VALUES(last_updated_tick))
                                """, (m['road_id'], m['intersection_id'], m.get('c_pkt', 0), m['s_occ'], m['x_occ'], m['n_occ'], tick))

                            elif qid == 'RD-VEH-PKT':
                                print(f"[SummaryUpdater][{tick}][{qid}] Checkpointing final vehicle aggregate: {m}")
                                cursor.execute("""
                                    INSERT INTO summary_road_metrics (road_id, intersection_id, total_vehicles, last_updated_tick)
                                    VALUES (%s, %s, %s, %s)
                                    ON DUPLICATE KEY UPDATE
                                    total_vehicles = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(total_vehicles), total_vehicles),
                                    last_updated_tick = GREATEST(COALESCE(last_updated_tick, -1), VALUES(last_updated_tick))
                                """, (m['road_id'], m['intersection_id'], m['s_veh'], tick))
                                
                            elif qid == 'RD-EVT-PKT':
                                print(f"[SummaryUpdater][{tick}][{qid}] Checkpointing final event aggregate: {m}")
                                cursor.execute("""
                                    INSERT INTO summary_event_counts (road_id, intersection_id, event_type, total_count, last_updated_tick)
                                    VALUES (%s, %s, %s, %s, %s)
                                    ON DUPLICATE KEY UPDATE
                                    total_count = IF(COALESCE(last_updated_tick, -1) <= VALUES(last_updated_tick), VALUES(total_count), total_count),
                                    last_updated_tick = GREATEST(COALESCE(last_updated_tick, -1), VALUES(last_updated_tick))
                                """, (m['road_id'], m['intersection_id'], m['event_type'], m['c_evt'], tick))
                    except Exception as e:
                        print(f"[SummaryUpdater] Error parsing row {entry['id']}: {e}")

                # Commit changes and update state
                if max_id_processed > last_buffer_id:
                    cursor.execute("UPDATE summary_updater_state SET last_processed_buffer_id = %s WHERE id = 1", (max_id_processed,))
                    conn.commit()
                    print(f"[SummaryUpdater] Summary checkpoint synchronized up to Tick {current_tick}.")
                
                last_run_cycle = current_cycle

        except Exception as e:
            print(f"[SummaryUpdater] Loop Error: {e}")
        finally:
            if conn:
                conn.close()
        
        time.sleep(2) # Check system tick every 2 seconds

if __name__ == "__main__":
    update_summaries()

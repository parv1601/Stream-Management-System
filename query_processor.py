import mysql.connector
import time
import json
import os

with open('config.json', 'r') as f:
    config_file = json.load(f)
DB_CONFIG = config_file['database']

class QueryProcessor:
    def __init__(self, db_config):
        self.conn = mysql.connector.connect(**db_config)
        self.cursor = self.conn.cursor(dictionary=True)
        self.last_tick = None
        print("Query Processor initialized and connected to the database.")

    def get_current_tick(self):
        
        self.conn.commit() # commit clears the current transaction read snapshot, allowing us to see updates made by the Input Monitor.
        self.cursor.execute("SELECT current_tick FROM system_tick WHERE id = 1")
        row = self.cursor.fetchone()
        return row['current_tick'] if row else None

    def load_query_repository(self):
        self.cursor.execute("SELECT * FROM query_repository")
        return self.cursor.fetchall()

    def process_queries(self, current_tick):
        queries = self.load_query_repository()
        
        for q in queries:
            qid = q['query_id']
            sql = q['query_sql']
            freq = q['frequency_sec']
            last_run = q['last_run']

            # Tick represents the "stream time" not real time!
            # Run if: last_run is 0 (first time) OR enough ticks have passed
            should_run = False
            
            if last_run == 0:
                # First run - execute immediately
                should_run = True
            elif (current_tick - last_run) >= freq:
                # Enough ticks have passed
                should_run = True
            
            if should_run:
                print(f"[DEBUG] [{current_tick}] Executing {qid}: {q['description']}")
                
                try:
                    # Replace placeholder to allow querying exactly the current tick's data
                    sql_to_run = sql.replace('{CURRENT_TICK}', str(current_tick))
                    self.cursor.execute(sql_to_run)
                    results = self.cursor.fetchall()

                    if results:
                        res_json = json.dumps(results, default=str)
                        self.cursor.execute(
                            "INSERT INTO output_buffer (query_id, ts, result) VALUES (%s, %s, %s)",
                            (qid, current_tick, res_json)
                        )
                        print(f"[DEBUG]       -> Stored {len(results)} results in output_buffer.")
                    else:
                        print(f"[DEBUG]       -> No results for this query.")
                    
                    
                    self.cursor.execute(
                        "UPDATE query_repository SET last_run = %s WHERE query_id = %s",
                        (current_tick, qid)
                    )
                    self.conn.commit()

                except Exception as e:
                    print(f"[ERROR] executing {qid}: {e}")

    def listen(self, poll_interval=1):
        print("[DEBUG] Query Processor: Listening for tick changes...")
        
        while True:
            try:
                current_tick = self.get_current_tick()
                if current_tick and current_tick != self.last_tick:
                    print(f"\n[DEBUG] >>> Tick Advanced to {current_tick} <<<")
                    self.process_queries(current_tick)
                    self.last_tick = current_tick
                
                time.sleep(poll_interval)
            except KeyboardInterrupt:
                print("\n[DEBUG] Query Processor stopped by user.")
                break
            except Exception as e:
                print(f"[ERROR] Processor loop error: {e}")
                import traceback
                traceback.print_exc()
                time.sleep(5) 

if __name__ == "__main__":
    processor = QueryProcessor(DB_CONFIG)
    processor.listen()

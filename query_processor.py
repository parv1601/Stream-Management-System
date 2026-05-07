import mysql.connector
import time
import json
import os
from query_builder import QueryConfigError, build_sql

with open('config.json', 'r') as f:
    config_file = json.load(f)
DB_CONFIG = config_file['database']

SOURCE_ACTIVE_NAMES = {
    'sensor_stream': {'sensor', 'sensor_stream'},
    'event_stream': {'event', 'event_stream'},
    'command_stream': {'command', 'command_stream'},
}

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
        queries = self.cursor.fetchall()
        priority = {
            'RD-SPEED-PKT': 10,
            'RD-OCC-PKT': 20,
            'RD-VEH-PKT': 30,
            'RD-EVT-PKT': 40,
            'IS-SPEED-PKT': 50,
            'IS-OCC-PKT': 60,
            'IS-VEH-PKT': 70,
            'IS-EVT-PKT': 80,
        }
        return sorted(queries, key=lambda q: (priority.get(q.get('query_id'), 100), q.get('query_id', '')))

    def load_active_sensors(self):
        try:
            if not os.path.exists('active_sensors.json'):
                return set()
            with open('active_sensors.json', 'r') as f:
                data = json.load(f)
            return {str(item) for item in data} if isinstance(data, list) else set()
        except Exception as e:
            print(f"[DEBUG] Could not read active_sensors.json: {e}")
            return set()

    def is_query_source_active(self, query_config, active_sensors):
        source = query_config.get('source')
        names = SOURCE_ACTIVE_NAMES.get(source, {source})
        return bool(names & active_sensors)

    def latest_cumulative_results(self, query_id):
        self.cursor.execute(
            """
            SELECT result
            FROM output_buffer
            WHERE query_id = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            (query_id,)
        )
        row = self.cursor.fetchone()
        if not row:
            return []
        try:
            parsed = json.loads(row['result'])
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    def row_key(self, row, group_by):
        return tuple(str(row.get(field, '')) for field in group_by)

    def numeric_value(self, value, default=0):
        if value is None:
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def restore_number_type(self, value):
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    def coalesce_number(self, value, default=0):
        if value is None:
            return default
        return self.numeric_value(value, default)

    def positive_or_none(self, value):
        if value is None:
            return None
        numeric = self.numeric_value(value)
        return numeric if numeric >= 0 else None

    def min_or_none(self, value):
        if value is None:
            return None
        numeric = self.numeric_value(value)
        return numeric if numeric < 9999 else None

    def fetch_road_summary(self, road_id, intersection_id):
        self.cursor.execute(
            """
            SELECT road_id, intersection_id, pkt_count, sum_speed, max_speed, min_speed,
                   sum_occupancy, max_occupancy, min_occupancy, total_vehicles
            FROM summary_road_metrics
            WHERE road_id = %s AND intersection_id = %s
            """,
            (road_id, intersection_id)
        )
        return self.cursor.fetchone()

    def fetch_event_summary(self, road_id, intersection_id, event_type):
        self.cursor.execute(
            """
            SELECT road_id, intersection_id, event_type, total_count
            FROM summary_event_counts
            WHERE road_id = %s AND intersection_id = %s AND event_type = %s
            """,
            (road_id, intersection_id, event_type)
        )
        return self.cursor.fetchone()

    def upsert_road_speed(self, row, current_tick):
        road_id = row.get('road_id')
        intersection_id = row.get('intersection_id')
        prev = self.fetch_road_summary(road_id, intersection_id)
        curr_count = self.coalesce_number(row.get('c_pkt'))
        curr_sum = self.coalesce_number(row.get('s_spd'))
        curr_max = self.positive_or_none(row.get('x_spd'))
        curr_min = self.min_or_none(row.get('n_spd'))

        prev_count = self.coalesce_number(prev.get('pkt_count') if prev else None)
        prev_sum = self.coalesce_number(prev.get('sum_speed') if prev else None)
        prev_max = self.positive_or_none(prev.get('max_speed') if prev else None)
        prev_min = self.min_or_none(prev.get('min_speed') if prev else None)

        initializing = prev is None or prev.get('pkt_count') is None or prev_count == 0
        print(f"[AGG][{current_tick}][RD-SPEED-PKT] {'Initializing' if initializing else 'Incrementing'} {road_id}/{intersection_id}")
        print(f"[AGG][{current_tick}][RD-SPEED-PKT] Previous summary: {prev}")
        print(f"[AGG][{current_tick}][RD-SPEED-PKT] Current tick values: {row}")

        new_count = prev_count + curr_count
        new_sum = prev_sum + curr_sum
        new_max = curr_max if prev_max is None else (max(prev_max, curr_max) if curr_max is not None else prev_max)
        new_min = curr_min if prev_min is None else (min(prev_min, curr_min) if curr_min is not None else prev_min)
        avg_speed = new_sum / new_count if new_count else 0

        self.cursor.execute(
            """
            INSERT INTO summary_road_metrics
                (road_id, intersection_id, pkt_count, sum_speed, max_speed, min_speed, last_updated_tick)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                pkt_count = VALUES(pkt_count),
                sum_speed = VALUES(sum_speed),
                max_speed = VALUES(max_speed),
                min_speed = VALUES(min_speed),
                last_updated_tick = VALUES(last_updated_tick)
            """,
            (road_id, intersection_id, int(new_count), new_sum, new_max if new_max is not None else 0, new_min if new_min is not None else 0, current_tick)
        )
        final = {
            'road_id': road_id,
            'intersection_id': intersection_id,
            'c_pkt': self.restore_number_type(new_count),
            's_spd': self.restore_number_type(new_sum),
            'x_spd': self.restore_number_type(new_max or 0),
            'n_spd': self.restore_number_type(new_min or 0),
            'avg_speed': avg_speed,
        }
        print(f"[AGG][{current_tick}][RD-SPEED-PKT] Computed aggregate: {final}")
        return final

    def upsert_road_occupancy(self, row, current_tick):
        road_id = row.get('road_id')
        intersection_id = row.get('intersection_id')
        prev = self.fetch_road_summary(road_id, intersection_id)
        curr_count = self.coalesce_number(row.get('c_pkt'))
        curr_sum = self.coalesce_number(row.get('s_occ'))
        curr_max = self.positive_or_none(row.get('x_occ'))
        curr_min = self.min_or_none(row.get('n_occ'))

        prev_count = self.coalesce_number(prev.get('pkt_count') if prev else None)
        prev_sum = self.coalesce_number(prev.get('sum_occupancy') if prev else None)
        prev_max = self.positive_or_none(prev.get('max_occupancy') if prev else None)
        prev_min = self.min_or_none(prev.get('min_occupancy') if prev else None)

        initializing = prev is None or prev.get('sum_occupancy') is None
        if initializing:
            print(f"[AGG][{current_tick}][RD-OCC-PKT] NULL/no previous occupancy summary detected for {road_id}/{intersection_id}")
        print(f"[AGG][{current_tick}][RD-OCC-PKT] {'Initializing' if initializing else 'Incrementing'} {road_id}/{intersection_id}")
        print(f"[AGG][{current_tick}][RD-OCC-PKT] Previous summary: {prev}")
        print(f"[AGG][{current_tick}][RD-OCC-PKT] Current tick values: {row}")

        # pkt_count is shared with speed metrics; speed query is processed first.
        # If this is the first metric for the road, initialize it from the current tick.
        new_count = prev_count if prev_count > 0 else curr_count
        new_sum = prev_sum + curr_sum
        new_max = curr_max if prev_max is None else (max(prev_max, curr_max) if curr_max is not None else prev_max)
        new_min = curr_min if prev_min is None else (min(prev_min, curr_min) if curr_min is not None else prev_min)
        avg_occupancy = new_sum / new_count if new_count else 0

        self.cursor.execute(
            """
            INSERT INTO summary_road_metrics
                (road_id, intersection_id, pkt_count, sum_occupancy, max_occupancy, min_occupancy, last_updated_tick)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                pkt_count = GREATEST(COALESCE(pkt_count, 0), VALUES(pkt_count)),
                sum_occupancy = VALUES(sum_occupancy),
                max_occupancy = VALUES(max_occupancy),
                min_occupancy = VALUES(min_occupancy),
                last_updated_tick = VALUES(last_updated_tick)
            """,
            (road_id, intersection_id, int(new_count), new_sum, new_max if new_max is not None else 0, new_min if new_min is not None else 0, current_tick)
        )
        final = {
            'road_id': road_id,
            'intersection_id': intersection_id,
            'c_pkt': self.restore_number_type(new_count),
            's_occ': self.restore_number_type(new_sum),
            'x_occ': self.restore_number_type(new_max or 0),
            'n_occ': self.restore_number_type(new_min or 0),
            'avg_occupancy': avg_occupancy,
        }
        print(f"[AGG][{current_tick}][RD-OCC-PKT] Computed aggregate: {final}")
        return final

    def upsert_road_vehicles(self, row, current_tick):
        road_id = row.get('road_id')
        intersection_id = row.get('intersection_id')
        prev = self.fetch_road_summary(road_id, intersection_id)
        prev_total = self.coalesce_number(prev.get('total_vehicles') if prev else None)
        curr_total = self.coalesce_number(row.get('s_veh'))
        initializing = prev is None or prev.get('total_vehicles') is None
        print(f"[AGG][{current_tick}][RD-VEH-PKT] {'Initializing' if initializing else 'Incrementing'} {road_id}/{intersection_id}")
        print(f"[AGG][{current_tick}][RD-VEH-PKT] Previous summary: {prev}")
        print(f"[AGG][{current_tick}][RD-VEH-PKT] Current tick values: {row}")
        new_total = prev_total + curr_total
        self.cursor.execute(
            """
            INSERT INTO summary_road_metrics (road_id, intersection_id, total_vehicles, last_updated_tick)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                total_vehicles = VALUES(total_vehicles),
                last_updated_tick = VALUES(last_updated_tick)
            """,
            (road_id, intersection_id, int(new_total), current_tick)
        )
        final = {'road_id': road_id, 'intersection_id': intersection_id, 's_veh': self.restore_number_type(new_total)}
        print(f"[AGG][{current_tick}][RD-VEH-PKT] Computed aggregate: {final}")
        return final

    def upsert_road_events(self, row, current_tick):
        road_id = row.get('road_id')
        intersection_id = row.get('intersection_id')
        event_type = row.get('event_type')
        prev = self.fetch_event_summary(road_id, intersection_id, event_type)
        prev_count = self.coalesce_number(prev.get('total_count') if prev else None)
        curr_count = self.coalesce_number(row.get('c_evt'))
        initializing = prev is None or prev.get('total_count') is None
        print(f"[AGG][{current_tick}][RD-EVT-PKT] {'Initializing' if initializing else 'Incrementing'} {road_id}/{intersection_id}/{event_type}")
        print(f"[AGG][{current_tick}][RD-EVT-PKT] Previous summary: {prev}")
        print(f"[AGG][{current_tick}][RD-EVT-PKT] Current tick values: {row}")
        new_count = prev_count + curr_count
        self.cursor.execute(
            """
            INSERT INTO summary_event_counts (road_id, intersection_id, event_type, total_count, last_updated_tick)
            VALUES (%s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                total_count = VALUES(total_count),
                last_updated_tick = VALUES(last_updated_tick)
            """,
            (road_id, intersection_id, event_type, int(new_count), current_tick)
        )
        final = {
            'road_id': road_id,
            'intersection_id': intersection_id,
            'event_type': event_type,
            'c_evt': self.restore_number_type(new_count),
        }
        print(f"[AGG][{current_tick}][RD-EVT-PKT] Computed aggregate: {final}")
        return final

    def read_intersection_speed(self, intersection_id):
        self.cursor.execute(
            """
            SELECT intersection_id,
                   COALESCE(SUM(COALESCE(sum_speed, 0)), 0) AS s_spd,
                   COALESCE(SUM(COALESCE(pkt_count, 0)), 0) AS c_pkt,
                   MAX(NULLIF(max_speed, -1)) AS x_spd,
                   MIN(NULLIF(min_speed, 9999)) AS n_spd
            FROM summary_road_metrics
            WHERE intersection_id = %s
            GROUP BY intersection_id
            """,
            (intersection_id,)
        )
        row = self.cursor.fetchone()
        if not row:
            return None
        count = self.coalesce_number(row.get('c_pkt'))
        return {
            'intersection_id': row['intersection_id'],
            's_spd': self.restore_number_type(self.coalesce_number(row.get('s_spd'))),
            'x_spd': self.restore_number_type(self.coalesce_number(row.get('x_spd'))),
            'n_spd': self.restore_number_type(self.coalesce_number(row.get('n_spd'))),
            'c_pkt': self.restore_number_type(count),
            'avg_speed': self.coalesce_number(row.get('s_spd')) / count if count else 0,
        }

    def read_intersection_occupancy(self, intersection_id):
        self.cursor.execute(
            """
            SELECT intersection_id,
                   COALESCE(SUM(COALESCE(sum_occupancy, 0)), 0) AS s_occ,
                   COALESCE(SUM(COALESCE(pkt_count, 0)), 0) AS c_pkt,
                   MAX(NULLIF(max_occupancy, -1)) AS x_occ,
                   MIN(NULLIF(min_occupancy, 9999)) AS n_occ
            FROM summary_road_metrics
            WHERE intersection_id = %s
            GROUP BY intersection_id
            """,
            (intersection_id,)
        )
        row = self.cursor.fetchone()
        if not row:
            return None
        count = self.coalesce_number(row.get('c_pkt'))
        return {
            'intersection_id': row['intersection_id'],
            's_occ': self.restore_number_type(self.coalesce_number(row.get('s_occ'))),
            'x_occ': self.restore_number_type(self.coalesce_number(row.get('x_occ'))),
            'n_occ': self.restore_number_type(self.coalesce_number(row.get('n_occ'))),
            'c_pkt': self.restore_number_type(count),
            'avg_occupancy': self.coalesce_number(row.get('s_occ')) / count if count else 0,
        }

    def read_intersection_vehicles(self, intersection_id):
        self.cursor.execute(
            """
            SELECT intersection_id, COALESCE(SUM(COALESCE(total_vehicles, 0)), 0) AS s_veh
            FROM summary_road_metrics
            WHERE intersection_id = %s
            GROUP BY intersection_id
            """,
            (intersection_id,)
        )
        row = self.cursor.fetchone()
        if not row:
            return None
        return {'intersection_id': row['intersection_id'], 's_veh': self.restore_number_type(self.coalesce_number(row.get('s_veh')))}

    def read_intersection_events(self, intersection_id, event_type):
        self.cursor.execute(
            """
            SELECT intersection_id, event_type, COALESCE(SUM(COALESCE(total_count, 0)), 0) AS c_evt
            FROM summary_event_counts
            WHERE intersection_id = %s AND event_type = %s
            GROUP BY intersection_id, event_type
            """,
            (intersection_id, event_type)
        )
        row = self.cursor.fetchone()
        if not row:
            return None
        return {
            'intersection_id': row['intersection_id'],
            'event_type': row['event_type'],
            'c_evt': self.restore_number_type(self.coalesce_number(row.get('c_evt'))),
        }

    def snapshot_from_summary(self, query_id, current_tick):
        print(f"[AGG][{current_tick}][{query_id}] No current tick rows; checking summary state for graph-ready snapshot.")

        if query_id == 'RD-SPEED-PKT':
            self.cursor.execute(
                """
                SELECT road_id, intersection_id, pkt_count AS c_pkt, sum_speed AS s_spd,
                       max_speed AS x_spd, min_speed AS n_spd
                FROM summary_road_metrics
                WHERE COALESCE(pkt_count, 0) > 0
                ORDER BY road_id, intersection_id
                """
            )
            rows = self.cursor.fetchall()
            final = []
            for row in rows:
                count = self.coalesce_number(row.get('c_pkt'))
                item = dict(row)
                item['avg_speed'] = self.coalesce_number(row.get('s_spd')) / count if count else 0
                final.append(item)
            print(f"[AGG][{current_tick}][{query_id}] Snapshot rows from summary: {final}")
            return final

        if query_id == 'RD-OCC-PKT':
            self.cursor.execute(
                """
                SELECT road_id, intersection_id, pkt_count AS c_pkt, sum_occupancy AS s_occ,
                       max_occupancy AS x_occ, min_occupancy AS n_occ
                FROM summary_road_metrics
                WHERE COALESCE(pkt_count, 0) > 0 AND COALESCE(sum_occupancy, 0) > 0
                ORDER BY road_id, intersection_id
                """
            )
            rows = self.cursor.fetchall()
            final = []
            for row in rows:
                count = self.coalesce_number(row.get('c_pkt'))
                item = dict(row)
                item['avg_occupancy'] = self.coalesce_number(row.get('s_occ')) / count if count else 0
                final.append(item)
            print(f"[AGG][{current_tick}][{query_id}] Snapshot rows from summary: {final}")
            return final

        if query_id == 'RD-VEH-PKT':
            self.cursor.execute(
                """
                SELECT road_id, intersection_id, total_vehicles AS s_veh
                FROM summary_road_metrics
                WHERE COALESCE(total_vehicles, 0) > 0
                ORDER BY road_id, intersection_id
                """
            )
            final = self.cursor.fetchall()
            print(f"[AGG][{current_tick}][{query_id}] Snapshot rows from summary: {final}")
            return final

        if query_id == 'RD-EVT-PKT':
            self.cursor.execute(
                """
                SELECT road_id, intersection_id, event_type, total_count AS c_evt
                FROM summary_event_counts
                WHERE COALESCE(total_count, 0) > 0
                ORDER BY road_id, intersection_id, event_type
                """
            )
            final = self.cursor.fetchall()
            print(f"[AGG][{current_tick}][{query_id}] Snapshot rows from summary: {final}")
            return final

        if query_id == 'IS-SPEED-PKT':
            self.cursor.execute(
                """
                SELECT DISTINCT intersection_id
                FROM summary_road_metrics
                WHERE COALESCE(pkt_count, 0) > 0
                ORDER BY intersection_id
                """
            )
            final = [self.read_intersection_speed(row['intersection_id']) for row in self.cursor.fetchall()]
            final = [row for row in final if row]
            print(f"[AGG][{current_tick}][{query_id}] Snapshot rows from summary: {final}")
            return final

        if query_id == 'IS-OCC-PKT':
            self.cursor.execute(
                """
                SELECT DISTINCT intersection_id
                FROM summary_road_metrics
                WHERE COALESCE(pkt_count, 0) > 0 AND COALESCE(sum_occupancy, 0) > 0
                ORDER BY intersection_id
                """
            )
            final = [self.read_intersection_occupancy(row['intersection_id']) for row in self.cursor.fetchall()]
            final = [row for row in final if row]
            print(f"[AGG][{current_tick}][{query_id}] Snapshot rows from summary: {final}")
            return final

        if query_id == 'IS-VEH-PKT':
            self.cursor.execute(
                """
                SELECT DISTINCT intersection_id
                FROM summary_road_metrics
                WHERE COALESCE(total_vehicles, 0) > 0
                ORDER BY intersection_id
                """
            )
            final = [self.read_intersection_vehicles(row['intersection_id']) for row in self.cursor.fetchall()]
            final = [row for row in final if row]
            print(f"[AGG][{current_tick}][{query_id}] Snapshot rows from summary: {final}")
            return final

        if query_id == 'IS-EVT-PKT':
            self.cursor.execute(
                """
                SELECT intersection_id, event_type
                FROM summary_event_counts
                WHERE COALESCE(total_count, 0) > 0
                GROUP BY intersection_id, event_type
                ORDER BY intersection_id, event_type
                """
            )
            final = [
                self.read_intersection_events(row['intersection_id'], row['event_type'])
                for row in self.cursor.fetchall()
            ]
            final = [row for row in final if row]
            print(f"[AGG][{current_tick}][{query_id}] Snapshot rows from summary: {final}")
            return final

        return []

    def apply_summary_pipeline(self, query_id, query_config, tick_results, current_tick):
        if not tick_results:
            return self.snapshot_from_summary(query_id, current_tick)

        final_rows = []
        if query_id == 'RD-SPEED-PKT':
            final_rows = [self.upsert_road_speed(row, current_tick) for row in tick_results]
        elif query_id == 'RD-OCC-PKT':
            final_rows = [self.upsert_road_occupancy(row, current_tick) for row in tick_results]
        elif query_id == 'RD-VEH-PKT':
            final_rows = [self.upsert_road_vehicles(row, current_tick) for row in tick_results]
        elif query_id == 'RD-EVT-PKT':
            final_rows = [self.upsert_road_events(row, current_tick) for row in tick_results]
        elif query_id == 'IS-SPEED-PKT':
            for intersection_id in sorted({row.get('intersection_id') for row in tick_results if row.get('intersection_id')}):
                final = self.read_intersection_speed(intersection_id)
                if final:
                    print(f"[AGG][{current_tick}][IS-SPEED-PKT] Graph-ready aggregate from summary: {final}")
                    final_rows.append(final)
        elif query_id == 'IS-OCC-PKT':
            for intersection_id in sorted({row.get('intersection_id') for row in tick_results if row.get('intersection_id')}):
                final = self.read_intersection_occupancy(intersection_id)
                if final:
                    print(f"[AGG][{current_tick}][IS-OCC-PKT] Graph-ready aggregate from summary: {final}")
                    final_rows.append(final)
        elif query_id == 'IS-VEH-PKT':
            for intersection_id in sorted({row.get('intersection_id') for row in tick_results if row.get('intersection_id')}):
                final = self.read_intersection_vehicles(intersection_id)
                if final:
                    print(f"[AGG][{current_tick}][IS-VEH-PKT] Graph-ready aggregate from summary: {final}")
                    final_rows.append(final)
        elif query_id == 'IS-EVT-PKT':
            keys = sorted({
                (row.get('intersection_id'), row.get('event_type'))
                for row in tick_results
                if row.get('intersection_id') and row.get('event_type')
            })
            for intersection_id, event_type in keys:
                final = self.read_intersection_events(intersection_id, event_type)
                if final:
                    print(f"[AGG][{current_tick}][IS-EVT-PKT] Graph-ready aggregate from summary: {final}")
                    final_rows.append(final)
        else:
            print(f"[AGG][{current_tick}][{query_id}] No summary-table mapping; falling back to output_buffer cumulative merge.")
            final_rows = self.merge_cumulative_results(query_id, query_config, tick_results)

        return final_rows

    def merge_cumulative_results(self, query_id, query_config, tick_results):
        group_by = query_config.get('group_by') or []
        aggregations = query_config.get('aggregations') or []

        previous_rows = self.latest_cumulative_results(query_id)
        previous_by_key = {self.row_key(row, group_by): dict(row) for row in previous_rows}
        current_by_key = {self.row_key(row, group_by): dict(row) for row in tick_results}
        merged_rows = []

        aggregation_names = {agg.get('name') for agg in aggregations if isinstance(agg, dict)}
        avg_count_aliases = {
            agg.get('name'): agg.get('count_field') or f"__count_{agg.get('name')}"
            for agg in aggregations
            if isinstance(agg, dict) and str(agg.get('operation', '')).lower() == 'avg'
        }

        for key in sorted(set(previous_by_key) | set(current_by_key)):
            prev = previous_by_key.get(key, {})
            curr = current_by_key.get(key, {})
            merged = {}

            for field in group_by:
                merged[field] = curr.get(field, prev.get(field))

            # Keep helper count columns for exact cumulative AVG calculations.
            for count_alias in avg_count_aliases.values():
                prev_count = self.numeric_value(prev.get(count_alias))
                curr_count = self.numeric_value(curr.get(count_alias))
                merged[count_alias] = self.restore_number_type(prev_count + curr_count)

            for agg in aggregations:
                name = agg.get('name')
                operation = str(agg.get('operation', '')).lower()
                if not name:
                    continue

                prev_value = self.numeric_value(prev.get(name))
                curr_value = self.numeric_value(curr.get(name))

                if operation in ('sum', 'count'):
                    value = prev_value + curr_value
                elif operation == 'max':
                    if name in prev and name in curr:
                        value = max(prev_value, curr_value)
                    else:
                        value = curr_value if name in curr else prev_value
                elif operation == 'min':
                    if name in prev and name in curr:
                        value = min(prev_value, curr_value)
                    else:
                        value = curr_value if name in curr else prev_value
                elif operation == 'avg':
                    count_alias = avg_count_aliases.get(name)
                    prev_count = self.numeric_value(prev.get(count_alias))
                    curr_count = self.numeric_value(curr.get(count_alias))
                    total_count = prev_count + curr_count
                    if total_count > 0:
                        value = ((prev_value * prev_count) + (curr_value * curr_count)) / total_count
                    else:
                        value = 0
                else:
                    value = curr.get(name, prev.get(name))

                merged[name] = self.restore_number_type(value)

            # Preserve non-aggregate fields from old SQL fallback rows if present.
            for row in (prev, curr):
                for field, value in row.items():
                    if field not in merged and field not in aggregation_names:
                        merged[field] = value

            merged_rows.append(merged)

        return merged_rows

    def should_store_cumulative_snapshot(self, query_config, results):
        return bool(results)

    def process_queries(self, current_tick):
        queries = self.load_query_repository()
        active_sensors = self.load_active_sensors()
        
        for q in queries:
            qid = q['query_id']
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
                    if q.get('query_config'):
                        query_config = q['query_config']
                        if isinstance(query_config, str):
                            query_config = json.loads(query_config)
                        if not self.is_query_source_active(query_config, active_sensors):
                            print(f"[DEBUG]       -> Skipping {qid}; source {query_config.get('source')} is not active.")
                            continue
                        sql_to_run, params = build_sql(query_config, current_tick)
                        self.cursor.execute(sql_to_run, params)
                        tick_results = self.cursor.fetchall()
                        print(f"[AGG][{current_tick}][{qid}] Current tick raw aggregate rows: {tick_results}")
                        results = self.apply_summary_pipeline(qid, query_config, tick_results, current_tick)
                    elif q.get('query_sql'):
                        # Temporary compatibility with repositories created before query_config.
                        sql_to_run = q['query_sql'].replace('{CURRENT_TICK}', str(current_tick))
                        self.cursor.execute(sql_to_run)
                        results = self.cursor.fetchall()
                    else:
                        raise QueryConfigError("query_config is missing")

                    if q.get('query_config') and self.should_store_cumulative_snapshot(query_config, results):
                        res_json = json.dumps(results, default=str)
                        self.cursor.execute(
                            "INSERT INTO output_buffer (query_id, ts, result) VALUES (%s, %s, %s)",
                            (qid, current_tick, res_json)
                        )
                        print(f"[AGG][{current_tick}][{qid}] Inserted graph-ready final aggregate rows into output_buffer: {results}")
                    elif results:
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

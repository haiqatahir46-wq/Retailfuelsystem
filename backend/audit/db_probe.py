"""Read-only health check of the PostgreSQL database: `py -m audit.db_probe`.

Prints the server settings, the connecting role and who may connect, every
table's rows, size, scans and when it was last analyzed, foreign keys without
an index, index use, duplicate indexes, the stored copies that can drift, and
how passwords are kept. Changes nothing. Used for the database audit of
7 Dec 2026."""
import asyncio

from app.config import load_settings
from app.db import connect


async def main() -> None:
    con = await connect(load_settings())
    try:
        print("== Server")
        r = await con.fetchrow(
            """SELECT current_database() AS db, split_part(version(), ' on ', 1) AS version,
                      pg_size_pretty(pg_database_size(current_database())) AS size,
                      current_setting('server_encoding') AS encoding, current_setting('TimeZone') AS tz,
                      current_setting('password_encryption') AS pwenc, current_setting('ssl') AS ssl,
                      current_setting('max_connections') AS maxconn,
                      current_user AS role, (SELECT rolsuper FROM pg_roles WHERE rolname = current_user) AS superuser,
                      inet_server_addr() AS server_addr""")
        for k, v in r.items():
            print(f"  {k}: {v}")
        try:
            print("  listen_addresses:", await con.fetchval("SHOW listen_addresses"))
        except Exception as e:  # noqa: BLE001
            print("  listen_addresses: (not readable)", type(e).__name__)
        print("  extensions:", [x["extname"] for x in await con.fetch("SELECT extname FROM pg_extension ORDER BY 1")])
        print("  roles that can log in:", [(x["rolname"], x["rolsuper"]) for x in await con.fetch(
            "SELECT rolname, rolsuper FROM pg_roles WHERE rolcanlogin ORDER BY 1")])
        try:
            rules = await con.fetch("SELECT type, database, user_name, address, auth_method FROM pg_hba_file_rules "
                                    "WHERE type IS NOT NULL ORDER BY line_number")
            print("  pg_hba rules:")
            for x in rules:
                print(f"    {x['type']:<8} db={x['database']} user={x['user_name']} addr={x['address']} auth={x['auth_method']}")
        except Exception as e:  # noqa: BLE001
            print("  pg_hba: (not readable)", type(e).__name__)

        print("\n== Tables (exact rows, size, scans)")
        tables = [x["relname"] for x in await con.fetch(
            "SELECT relname FROM pg_stat_user_tables ORDER BY relname")]
        for t in tables:
            rows = await con.fetchval(f'SELECT count(*) FROM "{t}"')
            s = await con.fetchrow(
                """SELECT pg_size_pretty(pg_total_relation_size(relid)) AS size, pg_total_relation_size(relid) AS bytes,
                          seq_scan, idx_scan, n_dead_tup, last_autovacuum, last_autoanalyze, last_analyze
                   FROM pg_stat_user_tables WHERE relname = $1""", t)
            print(f"  {t:<22} rows={rows:<7} size={s['size']:<8} seq_scan={s['seq_scan']:<6} "
                  f"idx_scan={s['idx_scan']} dead={s['n_dead_tup']} analyzed={(s['last_autoanalyze'] or s['last_analyze'])}")

        print("\n== Foreign keys whose column(s) no index starts with")
        missing = await con.fetch(
            """SELECT c.conrelid::regclass AS tbl, c.conname, pg_get_constraintdef(c.oid) AS def,
                      c.confdeltype AS on_delete
               FROM pg_constraint c
               WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace
                 AND NOT EXISTS (
                   SELECT 1 FROM pg_index i
                   WHERE i.indrelid = c.conrelid
                     AND (i.indkey::int2[])[0:array_length(c.conkey, 1) - 1] = c.conkey)
               ORDER BY 1, 2""")
        for x in missing:
            print(f"  {str(x['tbl']):<22} {x['def']}  (on delete: {x['on_delete']})")
        print(f"  total: {len(missing)}")

        print("\n== Index usage (scans since statistics began)")
        for x in await con.fetch(
                """SELECT relname, indexrelname, idx_scan, pg_size_pretty(pg_relation_size(indexrelid)) AS size
                   FROM pg_stat_user_indexes ORDER BY idx_scan, relname"""):
            print(f"  {x['relname']:<22} {x['indexrelname']:<45} scans={x['idx_scan']:<7} {x['size']}")
        print("  stats reset:", await con.fetchval(
            "SELECT stats_reset FROM pg_stat_database WHERE datname = current_database()"))

        print("\n== Duplicate indexes (same table, same columns)")
        dups = await con.fetch(
            """SELECT indrelid::regclass AS tbl, array_agg(indexrelid::regclass) AS idx
               FROM pg_index GROUP BY indrelid, indkey HAVING count(*) > 1""")
        print("  ", [(str(d["tbl"]), [str(i) for i in d["idx"]]) for d in dups] or "none")

        print("\n== Stored copies that can drift")
        print("  stations.no_of_nozzles wrong:", await con.fetchval(
            """SELECT count(*) FROM stations s WHERE s.no_of_nozzles IS DISTINCT FROM
               (SELECT count(*) FROM nozzles n JOIN pumps p ON p.pump_id = n.pump_id WHERE p.station_id = s.id)"""))
        print("  fuel_products.current_price differs from the open price_history row:", await con.fetchval(
            """SELECT count(*) FROM fuel_products fp WHERE fp.current_price IS DISTINCT FROM
               (SELECT ph.price FROM price_history ph WHERE ph.product_id = fp.product_id AND ph.effective_to IS NULL
                ORDER BY ph.effective_from DESC LIMIT 1)"""))
        print("  tanks whose level differs from opening + ledger (needs opening stock): see audit A5")
        print("  vehicle log amounts not = litres x price:", await con.fetchval(
            """SELECT count(*) FROM vehicle_transactions vt JOIN fuel_products fp ON fp.name = vt.fuel_type
               WHERE vt.liters IS NOT NULL AND vt.amount IS DISTINCT FROM round(vt.liters * fp.current_price, 2)"""))

        print("\n== Security at rest")
        print("  users:", await con.fetchval("SELECT count(*) FROM users"),
              "| password hashes not bcrypt:", await con.fetchval(
                  "SELECT count(*) FROM users WHERE password_hash NOT LIKE '$2_$%'"),
              "| stations with a device password not bcrypt:", await con.fetchval(
                  "SELECT count(*) FROM stations WHERE device_password_hash IS NOT NULL "
                  "AND device_password_hash NOT LIKE '$2_$%'"),
              "| two-step on:", await con.fetchval("SELECT count(*) FROM users WHERE two_step_enabled"))
        print("  audit_log rows:", await con.fetchval("SELECT count(*) FROM audit_log"),
              "| by table:", [(x["table_name"], x["n"]) for x in await con.fetch(
                  "SELECT table_name, count(*) AS n FROM audit_log GROUP BY 1 ORDER BY 2 DESC")])
        print("  public schema CREATE for PUBLIC:", await con.fetchval(
            "SELECT has_schema_privilege('public', 'public', 'CREATE')"))
    finally:
        await con.close()


asyncio.run(main())

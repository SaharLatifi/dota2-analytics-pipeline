import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq
import snowflake.connector
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / "dota2_dbt" / ".env")  # Load environment variables from .env file

REPO_ROOT = Path(__file__).resolve().parents[2]

# Outside the repo on purpose: a git clean or re-clone can't delete it, and the
# data can't be committed by accident. Override with BACKUP_ROOT or --backup-root.
DEFAULT_BACKUP_ROOT = "/mnt/c/dota2_backups"

# dbt snapshot schema (see dota2_dbt/snapshots/*.yml). Its SCD2 history can't be
# rebuilt from raw, because raw heroes/constants are replaced wholesale each run.
# dbt builds into its own database (the dbt profile), not the raw database.
SNAPSHOT_SCHEMA = "DOTA2_STAGING.SNAPSHOTS"

# Snowflake semi-structured types. The connector returns them as JSON text, so
# they are stored as strings in Parquet and flagged in the manifest so a restore
# can PARSE_JSON them back.
JSON_TYPES = {"VARIANT", "OBJECT", "ARRAY"}


def get_snowflake_connection():
    # Same credentials and env vars as the other ingestion scripts
    return snowflake.connector.connect(
        user=os.getenv("DESTINATION__SNOWFLAKE__CREDENTIALS__USERNAME"),
        password=os.getenv("DESTINATION__SNOWFLAKE__CREDENTIALS__PASSWORD"),
        account=os.getenv("DESTINATION__SNOWFLAKE__CREDENTIALS__HOST"),
        warehouse=os.getenv("DESTINATION__SNOWFLAKE__CREDENTIALS__WAREHOUSE"),
        database=os.getenv("DESTINATION__SNOWFLAKE__CREDENTIALS__DATABASE"),
        schema=os.getenv("SNOWFLAKE_SCHEMA"),
        role=os.getenv("DESTINATION__SNOWFLAKE__CREDENTIALS__ROLE")
    )


def quote_ident(name):
    # Quote identifiers exactly as Snowflake stores them (dlt names are uppercase)
    return '"' + name.replace('"', '""') + '"'


def split_schema(name):
    # "DATABASE.SCHEMA" or just "SCHEMA" (defaults to the raw database)
    if "." in name:
        database, schema = name.split(".", 1)
    else:
        database, schema = os.getenv("DESTINATION__SNOWFLAKE__CREDENTIALS__DATABASE"), name
    return database.upper(), schema.upper()


def list_tables(cursor, database, schema):
    # Every base table in the schema, discovered at run time (no hardcoded names)
    cursor.execute(
        f"""
        select table_name
        from {quote_ident(database)}.information_schema.tables
        where table_schema = %(schema)s
            and table_type = 'BASE TABLE'
        order by table_name
        """,
        {"schema": schema},
    )
    return [row[0] for row in cursor.fetchall()]


def get_column_types(cursor, database, schema, table):
    cursor.execute(
        f"""
        select column_name, data_type, numeric_precision, numeric_scale,
               character_maximum_length, is_nullable
        from {quote_ident(database)}.information_schema.columns
        where table_schema = %(schema)s
            and table_name = %(table)s
        order by ordinal_position
        """,
        {"schema": schema, "table": table},
    )
    columns = []
    for name, data_type, precision, scale, char_length, is_nullable in cursor.fetchall():
        columns.append({
            "name": name,
            "snowflake_type": data_type,
            "numeric_precision": precision,
            "numeric_scale": scale,
            "character_maximum_length": char_length,
            "is_nullable": is_nullable == "YES",
            "stored_as_json_string": data_type in JSON_TYPES,
        })
    return columns


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path, expected_rows):
    # Re-read the written file (metadata only) and compare against Snowflake's count
    file_rows = pq.read_metadata(path).num_rows
    return file_rows, file_rows == expected_rows


def export_table(cursor, database, schema, table, out_dir):
    full_name = f"{quote_ident(database)}.{quote_ident(schema)}.{quote_ident(table)}"
    print(f"[{schema}.{table}] started", flush=True)

    columns = get_column_types(cursor, database, schema, table)

    cursor.execute(f"select count(*) from {full_name}")
    snowflake_rows = cursor.fetchone()[0]

    # Arrow, not pandas: pandas turns integer columns with NULLs into floats.
    # Arrow keeps NUMBER(38,0) ids as integers, NULLs as NULLs and timestamp
    # time zones. force_return_table gives an empty table (with columns) for
    # empty tables instead of None.
    cursor.execute(f"select * from {full_name}")
    arrow_table = cursor.fetch_arrow_all(force_return_table=True, force_microsecond_precision=True)

    out_path = out_dir / f"{table}.parquet"
    pq.write_table(arrow_table, out_path)

    file_rows, rows_match = verify_file(out_path, snowflake_rows)
    file_size = out_path.stat().st_size
    status = "PASS" if rows_match and arrow_table.num_rows == snowflake_rows else "FAIL"

    parquet_types = {field.name: str(field.type) for field in arrow_table.schema}
    for column in columns:
        column["parquet_type"] = parquet_types.get(column["name"])

    print(
        f"[{schema}.{table}] rows={snowflake_rows} file_rows={file_rows} "
        f"size={file_size:,} bytes verified={status}",
        flush=True,
    )

    return {
        "database": database,
        "schema": schema,
        "table": table,
        "file": str(out_path.relative_to(out_dir.parent)),
        "snowflake_row_count": snowflake_rows,
        "file_row_count": file_rows,
        "file_size_bytes": file_size,
        "sha256": sha256_of(out_path),
        "columns": columns,
        "status": status,
    }


def write_manifest(backup_dir, started_at, schemas, results):
    manifest = {
        "export_started_at_utc": started_at.isoformat(),
        "export_finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "schemas": schemas,
        "notes": (
            "Columns with stored_as_json_string=true were VARIANT/OBJECT/ARRAY in "
            "Snowflake and are stored as JSON text; PARSE_JSON them on restore. "
            "Timestamps are stored at microsecond precision."
        ),
        "tables": results,
    }
    manifest_path = backup_dir / "manifest.json"
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2, default=str)
    return manifest_path


def main(backup_root, schemas):
    started_at = datetime.now(timezone.utc)
    backup_root = Path(backup_root).resolve()

    if REPO_ROOT in backup_root.parents or backup_root == REPO_ROOT:
        print(f"WARNING: backup root {backup_root} is inside the git repo; make sure it is gitignored")

    backup_dir = backup_root / f"snowflake_backup_{datetime.now():%Y%m%d_%H%M}"
    backup_dir.mkdir(parents=True, exist_ok=False)
    print(f"Backing up schemas {schemas} to {backup_dir}", flush=True)

    results = []
    connection = get_snowflake_connection()
    try:
        cursor = connection.cursor()
        try:
            for schema_name in schemas:
                database, schema = split_schema(schema_name)
                tables = list_tables(cursor, database, schema)
                print(f"Schema {database}.{schema}: {len(tables)} tables", flush=True)
                if not tables:
                    # A schema with nothing in it is almost always a wrong name, not a real result
                    print(f"[{database}.{schema}] FAILED: no tables found", flush=True)
                    results.append({
                        "database": database,
                        "schema": schema,
                        "table": "(no tables found)",
                        "status": "FAIL",
                    })
                    continue

                schema_dir = backup_dir / f"{database}.{schema}"
                schema_dir.mkdir()

                for table in tables:
                    # Per-table try/except so one failure doesn't stop the rest
                    try:
                        results.append(export_table(cursor, database, schema, table, schema_dir))
                    except Exception as e:
                        print(f"[{schema}.{table}] FAILED: {type(e).__name__}: {e}", flush=True)
                        results.append({
                            "database": database,
                            "schema": schema,
                            "table": table,
                            "status": "FAIL",
                            "error": f"{type(e).__name__}: {e}",
                        })
        finally:
            cursor.close()
    finally:
        connection.close()

    manifest_path = write_manifest(backup_dir, started_at, schemas, results)

    # Summary
    print("\n=== Backup summary ===")
    for r in results:
        rows = f"{r.get('snowflake_row_count', '?')} -> {r.get('file_row_count', '?')}"
        print(f"{r['status']:4}  {r['schema']}.{r['table']:<45} rows {rows}")
    failed = [r for r in results if r["status"] != "PASS"]
    print(f"\n{len(results) - len(failed)} PASS, {len(failed)} FAIL")
    print(f"Manifest: {manifest_path}")

    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Back up Snowflake tables to local Parquet files")
    parser.add_argument(
        "--backup-root",
        default=os.getenv("BACKUP_ROOT", DEFAULT_BACKUP_ROOT),
        help="Folder to create the timestamped backup folder in (default: BACKUP_ROOT or %(default)s)",
    )
    parser.add_argument(
        "--schemas",
        nargs="+",
        default=[os.getenv("SNOWFLAKE_SCHEMA"), SNAPSHOT_SCHEMA],
        help="Schemas to back up, as SCHEMA (raw database) or DATABASE.SCHEMA (default: the raw schema and %s)" % SNAPSHOT_SCHEMA,
    )
    args = parser.parse_args()
    if not all(args.schemas):
        raise ValueError("SNOWFLAKE_SCHEMA is missing from the .env file")
    raise SystemExit(main(args.backup_root, args.schemas))

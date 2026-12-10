import argparse
import json
import os
import sys
from pathlib import Path

import pyarrow.parquet as pq
from dotenv import load_dotenv

# Make the backup module importable regardless of how this script is invoked
sys.path.insert(0, str(Path(__file__).resolve().parent))
from backup_snowflake_tables import get_snowflake_connection, quote_ident

load_dotenv(Path(__file__).resolve().parents[2] / "dota2_dbt" / ".env")  # Load environment variables from .env file

# Every schema this script writes to must end with this. It exists so a typo
# can never point a restore at the real raw schema or a dbt schema.
RESTORE_SCHEMA_SUFFIX = "_RESTORE_TEST"
DEFAULT_TARGET_SCHEMA = "RAW_RESTORE_TEST"
STAGE_NAME = "RESTORE_STAGE"


def check_target_schema(target_schema, manifest=None):
    protected = {os.getenv("SNOWFLAKE_SCHEMA", "").upper(), "SNAPSHOTS"}
    if manifest:
        protected |= {t["schema"].upper() for t in manifest["tables"]}
    if not target_schema.endswith(RESTORE_SCHEMA_SUFFIX) or target_schema in protected:
        raise ValueError(
            f"Refusing to use schema {target_schema}: restore targets must end with "
            f"{RESTORE_SCHEMA_SUFFIX} and can't be a backed-up schema"
        )


def column_ddl_type(column):
    # Rebuild the original Snowflake type from the manifest, so a restore also works
    # in a new account where the source table no longer exists
    data_type = column["snowflake_type"]
    if data_type == "NUMBER":
        return f"NUMBER({column['numeric_precision']},{column['numeric_scale']})"
    if data_type == "TEXT":
        return "VARCHAR"
    return data_type


def column_select_expr(column):
    # Parquet columns keep their Snowflake names; JSON-as-text columns are parsed back
    field = f'$1:{quote_ident(column["name"])}'
    if column["stored_as_json_string"]:
        return f"parse_json({field}::varchar)"
    return f"{field}::{column_ddl_type(column)}"


def find_table(manifest, schema, table):
    for entry in manifest["tables"]:
        if entry["schema"] == schema and entry["table"] == table and entry["status"] == "PASS":
            return entry
    raise ValueError(f"{schema}.{table} is not in the manifest (or did not PASS)")


def create_schema(cursor, target_schema):
    cursor.execute(f"create schema if not exists {quote_ident(target_schema)}")
    print(f"Created schema {target_schema}")


def drop_schema(cursor, target_schema):
    cursor.execute(f"drop schema if exists {quote_ident(target_schema)}")
    print(f"Dropped schema {target_schema}")


def restore_table(cursor, backup_dir, entry, target_schema):
    table = entry["table"]
    columns = entry["columns"]
    parquet_path = (backup_dir / entry["file"]).resolve()
    target = f"{quote_ident(target_schema)}.{quote_ident(table)}"
    stage = f"{quote_ident(target_schema)}.{STAGE_NAME}"

    # 1. Empty table with the original column types
    column_defs = ",\n    ".join(f"{quote_ident(c['name'])} {column_ddl_type(c)}" for c in columns)
    cursor.execute(f"create or replace table {target} (\n    {column_defs}\n)")
    print(f"[{table}] created {target} ({len(columns)} columns)", flush=True)

    # 2. Upload the Parquet file to a temporary stage (dropped with the session)
    cursor.execute(f"create temporary stage if not exists {stage}")
    cursor.execute(f"put 'file://{parquet_path}' @{stage} auto_compress=false overwrite=true")
    print(f"[{table}] uploaded {parquet_path.name}", flush=True)

    # 3. COPY with an explicit column list, so types are cast back and JSON is parsed
    column_names = ", ".join(quote_ident(c["name"]) for c in columns)
    select_list = ",\n        ".join(column_select_expr(c) for c in columns)
    cursor.execute(
        f"""
        copy into {target} ({column_names})
        from (
            select
                {select_list}
            from @{stage}/{parquet_path.name}
        )
        file_format = (type = parquet use_logical_type = true)
        on_error = abort_statement
        """
    )
    print(f"[{table}] copied", flush=True)

    # 4. Compare row count and per-column NULL counts against the backup
    count_exprs = ", ".join(f"count({quote_ident(c['name'])})" for c in columns)
    cursor.execute(f"select count(*), {count_exprs} from {target}")
    restored = cursor.fetchone()
    restored_rows = restored[0]
    restored_nulls = {c["name"]: restored_rows - n for c, n in zip(columns, restored[1:])}

    arrow_table = pq.read_table(parquet_path)
    file_nulls = {name: arrow_table.column(name).null_count for name in arrow_table.column_names}

    null_mismatches = [name for name in restored_nulls if restored_nulls[name] != file_nulls.get(name)]
    rows_ok = restored_rows == entry["snowflake_row_count"]
    status = "PASS" if rows_ok and not null_mismatches else "FAIL"

    print("\n=== Restore test ===")
    print(f"{status}  {entry['schema']}.{table} -> {target_schema}.{table}")
    print(f"  rows: backup {entry['snowflake_row_count']}, restored {restored_rows}")
    print(f"  NULL counts: {len(columns) - len(null_mismatches)} of {len(columns)} columns match")
    if null_mismatches:
        print(f"  columns with different NULL counts: {null_mismatches}")
    return status


def main(args):
    target_schema = args.target_schema.upper()
    manifest = None
    if args.restore:
        backup_dir = Path(args.backup_dir)
        with open(backup_dir / "manifest.json") as f:
            manifest = json.load(f)
    check_target_schema(target_schema, manifest)

    connection = get_snowflake_connection()
    try:
        cursor = connection.cursor()
        try:
            if args.create_schema:
                create_schema(cursor, target_schema)
                return 0
            if args.drop_schema:
                drop_schema(cursor, target_schema)
                return 0

            entry = find_table(manifest, args.schema.upper(), args.table.upper())
            return 0 if restore_table(cursor, backup_dir, entry, target_schema) == "PASS" else 1
        finally:
            cursor.close()
    finally:
        connection.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Restore one backed-up table into a *_RESTORE_TEST schema. "
                    "Each step that changes Snowflake is a separate run."
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--create-schema", action="store_true", help="Create the restore test schema")
    action.add_argument("--restore", action="store_true", help="Restore --table from --backup-dir")
    action.add_argument("--drop-schema", action="store_true", help="Drop the restore test schema")
    parser.add_argument("--backup-dir", help="A snowflake_backup_YYYYMMDD_HHMM folder (needed for --restore)")
    parser.add_argument("--schema", default=os.getenv("SNOWFLAKE_SCHEMA"), help="Source schema in the backup (default: the raw schema)")
    parser.add_argument("--table", default="MATCHES", help="Table to restore (default: %(default)s)")
    parser.add_argument("--target-schema", default=DEFAULT_TARGET_SCHEMA, help="Must end with _RESTORE_TEST (default: %(default)s)")
    args = parser.parse_args()
    if args.restore and not args.backup_dir:
        parser.error("--restore needs --backup-dir")
    raise SystemExit(main(args))

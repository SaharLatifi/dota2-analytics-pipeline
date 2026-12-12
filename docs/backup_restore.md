# 💾 Backup & restore

The project runs on a Snowflake trial account. When the trial ends, the raw data (about a month of loads) is gone and can't be pulled from the API again, so it is backed up to local Parquet files before the trial ends.

**What is backed up.** Every table in the raw schema, found automatically: the dlt tables and their child tables, the dlt system tables (`_dlt_loads`, `_dlt_version`, `_dlt_pipeline_state`) and `control_match_processing_status`. The dbt snapshot tables in `DOTA2_STAGING.SNAPSHOTS` are backed up too, because their SCD2 history can't be rebuilt from raw.

**Where.** `/mnt/c/dota2_backups/snowflake_backup_YYYYMMDD_HHMM/`, outside the repo, with one folder per schema and one Parquet file per table. Set `BACKUP_ROOT` in `dota2_dbt/.env` or pass `--backup-root` to change it. The backup folder also gets a `manifest.json` with, for each table, the row counts, column types, file size and checksum. The repo's `.gitignore` also excludes `*.parquet` files.

**Run a backup.** This only reads from Snowflake, and prints PASS/FAIL for each table at the end. Don't run the pipeline at the same time.

```bash
python ingestion/backup/backup_snowflake_tables.py
```

**Restore a table.** Each step that changes Snowflake is a separate run. The script only writes to schemas whose names end in `_RESTORE_TEST`. It builds the table from the column types in the manifest, uploads the file with `PUT`, loads it with `COPY INTO`, and then compares the row count and each column's NULL count with the backup.

```bash
python ingestion/backup/restore_snowflake_table.py --create-schema
python ingestion/backup/restore_snowflake_table.py --restore --backup-dir /mnt/c/dota2_backups/snowflake_backup_YYYYMMDD_HHMM --table MATCHES
python ingestion/backup/restore_snowflake_table.py --drop-schema
```

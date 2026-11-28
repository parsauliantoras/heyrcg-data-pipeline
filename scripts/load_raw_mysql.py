"""Load every CSV under data/ into MySQL schema `heyrcg_raw`, unchanged.

All columns are VARCHAR so dirty values stay visible. Re-running drops and reloads.
Usage: python3 scripts/load_raw_mysql.py | mysql --local-infile=1 -uroot -h127.0.0.1 -P3307
"""
import csv
import pathlib

PROJECT_DIR = pathlib.Path(__file__).resolve().parent.parent
SCHEMA_NAME = "heyrcg_raw"


def build_load_sql(csv_path: pathlib.Path) -> str:
    """Return DROP/CREATE/LOAD statements for one CSV file."""
    table_name = csv_path.stem.replace("-", "_")
    with csv_path.open(newline="", encoding="utf-8") as csv_file:
        header = next(csv.reader(csv_file))
    column_ddl = ",\n  ".join(f"`{col}` VARCHAR(255) NULL" for col in header)
    column_list = ", ".join(f"`{col}`" for col in header)
    return f"""
DROP TABLE IF EXISTS `{table_name}`;
CREATE TABLE `{table_name}` (
  `_source_row_no` INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  {column_ddl}
) DEFAULT CHARSET = utf8mb4;
LOAD DATA LOCAL INFILE '{csv_path}'
INTO TABLE `{table_name}`
CHARACTER SET utf8mb4
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\\n'
IGNORE 1 LINES
({column_list});
"""


def main() -> None:
    print(f"CREATE DATABASE IF NOT EXISTS `{SCHEMA_NAME}`;\nUSE `{SCHEMA_NAME}`;")
    for csv_path in sorted(PROJECT_DIR.glob("data/*/*.csv")):
        print(build_load_sql(csv_path))


if __name__ == "__main__":
    main()

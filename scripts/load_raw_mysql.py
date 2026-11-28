"""Print SQL that loads every CSV under data/ into MySQL unchanged, for browsing in DBeaver only."""

import csv
import pathlib

from heyrcg import constants


def build_load_sql(csv_path: pathlib.Path) -> str:
    """Return DROP/CREATE/LOAD statements for one CSV file."""
    table_name = csv_path.stem.replace("-", "_")
    with csv_path.open(newline="", encoding="utf-8") as csv_file:
        header = next(csv.reader(csv_file))
    column_ddl = ",\n  ".join(f"`{column_name}` TEXT NULL" for column_name in header)
    column_list = ", ".join(f"`{column_name}`" for column_name in header)
    load_sql = f"""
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
    return load_sql


def main() -> None:
    """Print the SQL for every CSV under data/initial and data/delta."""
    schema_name = constants.MYSQL_BROWSE_SCHEMA_NAME
    print(f"CREATE DATABASE IF NOT EXISTS `{schema_name}`;\nUSE `{schema_name}`;")
    csv_paths = sorted(constants.DATA_INITIAL_DIR.glob("*.csv")) + sorted(constants.DATA_DELTA_DIR.glob("*.csv"))
    for csv_path in csv_paths:
        print(build_load_sql(csv_path))


if __name__ == "__main__":
    main()

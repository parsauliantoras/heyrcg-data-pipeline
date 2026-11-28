"""
Performance budgets from docs/specs §8, measured on the real data.

Test Classes and Methods:
    TestBudgets:
        - test_initial_within_budget:        run_initial <= 30 s wall time
        - test_incremental_within_budget:    run_incremental <= 10 s wall time
        - test_db_file_size:                 warehouse file <= 100 MB after initial + delta
        - test_initial_peak_memory:          `heyrcg initial` subprocess peak RSS <= 1 GB
"""

import resource
import subprocess
import sys
import time

import duckdb

from heyrcg import config, pipeline


class TestBudgets:
    def test_initial_within_budget(self, tmp_path):
        # Arrange
        connection = duckdb.connect(str(tmp_path / "budget.duckdb"))

        # Act
        started_at = time.perf_counter()
        pipeline.run_initial(connection, config.PipelineConfig())
        elapsed_seconds = time.perf_counter() - started_at
        connection.close()

        # Assert
        assert elapsed_seconds <= 30

    def test_incremental_within_budget(self, initial_warehouse):
        # Act
        started_at = time.perf_counter()
        pipeline.run_incremental(initial_warehouse, config.PipelineConfig(), "2024-04-01")
        elapsed_seconds = time.perf_counter() - started_at

        # Assert
        assert elapsed_seconds <= 10

    def test_db_file_size(self, tmp_path):
        # Arrange
        database_path = tmp_path / "size.duckdb"
        connection = duckdb.connect(str(database_path))
        pipeline.run_initial(connection, config.PipelineConfig())
        pipeline.run_incremental(connection, config.PipelineConfig(), "2024-04-01")
        connection.execute("CHECKPOINT")
        connection.close()

        # Act
        file_size_mb = database_path.stat().st_size / 1_000_000

        # Assert
        assert file_size_mb <= 100

    def test_initial_peak_memory(self, tmp_path):
        # Act
        completed = subprocess.run(
            [sys.executable, "-m", "heyrcg.cli", "initial", "--db", str(tmp_path / "memory.duckdb")],
            capture_output=True,
            check=False,
        )
        rss_unit_bytes = 1 if sys.platform == "darwin" else 1024
        peak_rss_bytes = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * rss_unit_bytes

        # Assert
        assert completed.returncode == 0
        assert peak_rss_bytes <= 1_000_000_000

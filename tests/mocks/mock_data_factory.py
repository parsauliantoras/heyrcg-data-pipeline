"""Load YAML test fixtures by dotted key."""

from pathlib import Path

import yaml


class MockDataFactory:
    """Reads fixture data from YAML files under tests/mocks/data."""

    @staticmethod
    def load_yaml(yaml_path: Path, key: str) -> object:
        """Return the value at a dotted key, e.g. 'late_file.happy_case'."""
        fixture_data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        for key_part in key.split("."):
            fixture_data = fixture_data[key_part]
        return fixture_data

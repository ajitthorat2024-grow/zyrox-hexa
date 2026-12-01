import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_every_local_port_is_bound_to_this_machine() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    ports = [port for service in compose["services"].values() for port in service.get("ports", [])]
    assert ports
    assert all(port.startswith("127.0.0.1:") for port in ports)


def test_application_roles_cannot_bypass_row_level_security() -> None:
    sql = (ROOT / "infra/local/postgres-init.sql").read_text(encoding="utf-8")
    roles = dict(re.findall(r"CREATE ROLE (\w+) ([^;]+);", sql))
    assert set(roles) == {"owner", "app"}
    for options in roles.values():
        assert "NOSUPERUSER" in options
        assert "NOBYPASSRLS" in options

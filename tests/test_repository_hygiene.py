"""Privacy and identifier hygiene tests for ha-hyperice-ble."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType

import pytest

from . import WRAP_ADDRESS

ROOT = Path(__file__).resolve().parent.parent
AUDIT = ROOT / "scripts" / "audit_no_secrets.py"
FIXTURES = ROOT / "tests" / "fixtures"
FIXTURE_NAMES = sorted(path.name for path in FIXTURES.glob("*.json"))

LEAKED_ADDRESS = "D4:3A:2C" + ":11:22:33"
LEAKED_ADDRESS_LE_HEX = "332211" + "2c3ad4"
LEAKED_SERIAL = "V2;" + "984712AB"
LEAKED_UUID = "9f2c4d11-8a7b" + "-41e2-9c01-" + "55aa77bb88cc"
LEAKED_HOME = "/" + "Users" + "/someone"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations() -> None:
    """No Home Assistant instance needed."""


@pytest.fixture(autouse=True)
def auto_enable_bluetooth() -> None:
    """No Bluetooth stack needed."""


def _load_audit(root: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("audit_no_secrets", AUDIT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = root
    return module


def test_repository_passes_audit_script() -> None:
    env = {k: v for k, v in os.environ.items() if k != "AUDIT_PRIVATE_VALUES"}
    result = subprocess.run(
        [sys.executable, str(AUDIT)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert "AUDIT PASSED" in result.stdout


def test_fixture_inventory_and_clean_brand_pngs() -> None:
    assert FIXTURE_NAMES == [
        "venom2_advertisements.json",
        "venom2_app_session.json",
        "venom2_buttons_and_charger.json",
        "venom2_gatt_and_timeout.json",
        "venom2_session_greeting.json",
    ]
    for name in FIXTURE_NAMES:
        data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        assert set(data) == {"description", "captured_date", "address", "records"}
        assert data["captured_date"] == "2026-12-26"
        assert data["address"] == WRAP_ADDRESS

    audit = _load_audit(ROOT)
    for folder in ("custom_components", "docs"):
        for png in (ROOT / folder).rglob("*.png"):
            assert audit.check_png_clean(png) == [], png.name


@pytest.mark.parametrize(
    ("content", "expected_fragment"),
    [
        (f'{{"addr": "{LEAKED_ADDRESS}"}}\n', "Hardware address"),
        (
            f'{{"raw": "0201060affba080d{LEAKED_ADDRESS_LE_HEX}"}}\n',
            "Embedded hardware address",
        ),
        (f'{{"serial": "{LEAKED_SERIAL}"}}\n', "Serial number"),
        (f'{{"hex": "{LEAKED_SERIAL.encode().hex()}"}}\n', "Serial number inside"),
        (f'{{"id": "{LEAKED_UUID}"}}\n', "Device identifier (UUID)"),
        (f'{{"path": "{LEAKED_HOME}/file.txt"}}\n', "Local user home path"),
    ],
)
def test_audit_catches_planted_identifiers(
    tmp_path: Path, content: str, expected_fragment: str
) -> None:
    script = tmp_path / "scripts" / "audit_no_secrets.py"
    script.parent.mkdir(parents=True)
    shutil.copy(AUDIT, script)
    (tmp_path / "sample.json").write_text(content, encoding="utf-8")

    env = {k: v for k, v in os.environ.items() if k != "AUDIT_PRIVATE_VALUES"}
    result = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert result.returncode == 1
    assert expected_fragment in result.stderr

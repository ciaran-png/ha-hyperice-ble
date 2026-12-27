"""Static consistency tests for the ha-hyperice-ble repository."""

from collections import Counter
from importlib import metadata
import json
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any

from awesomeversion import AwesomeVersion, AwesomeVersionStrategy
import probatio
import pytest
import yaml

from custom_components.hyperice_ble import PLATFORMS, START_ROUTINE_SCHEMA
from custom_components.hyperice_ble.binary_sensor import BINARY_SENSORS
from custom_components.hyperice_ble.button import BUTTONS
from custom_components.hyperice_ble.config_flow import (
    _browser_schema,
    _login_schema,
    _offline_schema,
)
from custom_components.hyperice_ble.const import (
    ATTR_DURATION_MINUTES,
    ATTR_HEAT,
    ATTR_VIBRATION,
    CONF_OFFLINE_INPUT,
    CONF_REDIRECT_URL,
    DOMAIN,
    SERVICE_START_ROUTINE,
)
from custom_components.hyperice_ble.number import NUMBERS
from custom_components.hyperice_ble.select import SELECTS
from custom_components.hyperice_ble.sensor import SENSORS
import homeassistant
from homeassistant.components.bluetooth.match import ble_device_matches
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import (
    ATTR_DEVICE_ID,
    CONF_ADDRESS,
    CONF_PASSWORD,
    CONF_USERNAME,
    __version__ as HA_VERSION,
)
from homeassistant.helpers.entity import EntityDescription

from .common import make_service_info

REPO = Path(__file__).parent.parent
INTEGRATION = REPO / "custom_components" / DOMAIN
WORKFLOWS = REPO / ".github" / "workflows"
FIXTURES = REPO / "tests" / "fixtures"
HA_COMPONENTS = Path(homeassistant.__file__).parent / "components"

README_FILE = REPO / "README.md"
CHANGELOG_FILE = REPO / "CHANGELOG.md"
PROTOCOL_NOTES_FILE = REPO / "docs" / "protocol.md"
DOCUMENTS = [README_FILE, CHANGELOG_FILE, PROTOCOL_NOTES_FILE]
README = README_FILE.read_text(encoding="utf-8")


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


MANIFEST = _load_json(INTEGRATION / "manifest.json")
STRINGS = _load_json(INTEGRATION / "strings.json")
ICONS = _load_json(INTEGRATION / "icons.json")
HACS = _load_json(REPO / "hacs.json")
SERVICES = yaml.safe_load((INTEGRATION / "services.yaml").read_text(encoding="utf-8"))

DESCRIPTIONS: dict[str, dict[str, EntityDescription]] = {
    "binary_sensor": {d.key: d for d in BINARY_SENSORS},
    "button": {d.key: d for d in BUTTONS},
    "number": {d.key: d for d in NUMBERS},
    "select": {d.key: d for d in SELECTS},
    "sensor": {d.key: d for d in SENSORS},
}
ENTITIES = [
    (platform, description)
    for platform, descriptions in DESCRIPTIONS.items()
    for description in descriptions.values()
]
ENTITY_IDS = [f"{platform}-{description.key}" for platform, description in ENTITIES]

SNAKE_CASE = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
PLACEHOLDER = re.compile(r"\{(\w+)\}")
SOURCE_FILES = sorted(INTEGRATION.rglob("*.py"))

UNPUBLISHED_FOLDERS = {
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "env",
    "htmlcov",
    "venv",
}
TEXT_SUFFIXES = {"", ".json", ".md", ".py", ".toml", ".txt", ".yaml", ".yml"}
PUBLISHED_TEXTS = sorted(
    path
    for path in REPO.rglob("*")
    if path.is_file()
    and path.suffix in TEXT_SUFFIXES
    and path.name not in {".coverage", ".DS_Store"}
    and not any(
        part in UNPUBLISHED_FOLDERS or part.startswith(".venv")
        for part in path.relative_to(REPO).parts
    )
)

UNWANTED_AS_WRITTEN = [r"\bA" + r"I\b", r"\bL" + r"LMs?\b", r"\bG" + r"PT\b"]
UNWANTED_IN_ANY_CASE = [
    "artificial intel" + "ligence",
    "language mod" + "els?",
    "chat" + "bot",
    "chat" + "gpt",
    "cla" + "ude",
    "gem" + "ini",
    "cop" + "ilot",
    "anth" + "ropic",
    "open" + "ai",
    r"\bdev" + r"in\b",
    "generated " + "(?:with|by)",
    "co-auth" + "ored",
    "(?<!home )(?<!home-)(?<!home_)(?<!home)" + r"\bassis" + "tant",
    "reverse" + "[ -]?engineer",
    r"\bha" + "ck",
    r"\bcra" + "ck",
    "jail" + "break",
    "expl" + "oit",
    "decomp" + "il",
    "disassem" + "bl",
    "dead" + "beef",
]

HELPER_PACKAGES = {
    "requirements_test.txt": "pytest-homeassistant",
    "requirements_test_min.txt": "pytest-homeassistant-custom-component",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations() -> None:
    """No Home Assistant instance needed for static repo tests."""


@pytest.fixture(autouse=True)
def auto_enable_bluetooth() -> None:
    """No Bluetooth manager needed for static repo tests."""


def _device_class_name(platform: str, device_class: object) -> str | None:
    names = _load_json(HA_COMPONENTS / platform / "strings.json")["entity_component"]
    return names.get(str(device_class), {}).get("name")


def _entity_name(platform: str, description: EntityDescription) -> str | None:
    translated = STRINGS["entity"].get(platform, {}).get(description.key, {})
    return translated.get("name") or _device_class_name(
        platform, description.device_class
    )


def _outside_code(text: str) -> str:
    return re.sub(r"^```.*?^```$", "", text, flags=re.MULTILINE | re.DOTALL)


def _headings(text: str) -> list[tuple[int, str]]:
    return [
        (len(m.group(1)), m.group(2).strip())
        for m in re.finditer(r"^(#{1,6}) (.+)$", _outside_code(text), re.MULTILINE)
    ]


def _anchor(heading: str) -> str:
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def _anchors(text: str) -> set[str]:
    seen: Counter[str] = Counter()
    out: set[str] = set()
    for _, heading in _headings(text):
        anc = _anchor(heading)
        out.add(f"{anc}-{seen[anc]}" if seen[anc] else anc)
        seen[anc] += 1
    return out


def _tables(text: str) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    table: list[list[str]] | None = None
    for line in _outside_code(text).splitlines():
        if not line.startswith("|"):
            table = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if table is None:
            table = []
            tables.append(table)
        if not all(re.fullmatch(r":?-+:?", c) for c in cells):
            table.append(cells)
    return tables


README_PLATFORMS = {
    "Sensor": "sensor",
    "Binary sensor": "binary_sensor",
    "Button": "button",
    "Number": "number",
    "Select": "select",
}
README_ENTITIES = [
    (
        row[0],
        README_PLATFORMS[row[1].partition(", ")[0]],
        row[1].partition(", ")[2],
        row[2],
    )
    for table in _tables(README)
    if table[0] == ["Entity", "Type", "Notes"]
    for row in table[1:]
]


def test_strings_match_english_translation_and_sections() -> None:
    assert _load_json(INTEGRATION / "translations" / "en.json") == STRINGS
    assert set(STRINGS) == {
        "config",
        "options",
        "entity",
        "issues",
        "exceptions",
        "services",
    }


def test_entity_platforms_and_names() -> None:
    assert sorted(DESCRIPTIONS) == sorted(p.value for p in PLATFORMS)
    for platform, description in ENTITIES:
        assert SNAKE_CASE.fullmatch(description.key)
        assert _entity_name(platform, description)

    for platform in sorted(DESCRIPTIONS):
        names = [_entity_name(platform, d) for d in DESCRIPTIONS[platform].values()]
        assert len(set(names)) == len(names)


def test_enum_and_select_state_translations() -> None:
    for desc in SENSORS:
        if desc.device_class is SensorDeviceClass.ENUM:
            states = STRINGS["entity"]["sensor"][desc.key]["state"]
            assert set(states) == set(desc.options or ())
    for sel in SELECTS:
        states = STRINGS["entity"]["select"][sel.key]["state"]
        assert set(states) == set(sel.options or ())


def test_icons_valid_and_state_icons_do_not_repeat_default() -> None:
    assert set(ICONS) == {"entity", "services"}
    for platform, entities in ICONS["entity"].items():
        for key, spec in entities.items():
            assert key in DESCRIPTIONS[platform]
            default = spec["default"]
            assert default.startswith("mdi:") and default == default.lower()
            for st_icon in spec.get("state", {}).values():
                assert st_icon.startswith("mdi:") and st_icon == st_icon.lower()
                assert st_icon != default


def test_services_schema_and_translations() -> None:
    assert set(SERVICES) == {SERVICE_START_ROUTINE}
    fields = SERVICES[SERVICE_START_ROUTINE]["fields"]
    keys = {str(k.schema): k for k in START_ROUTINE_SCHEMA.schema}
    assert (
        set(fields)
        == set(keys)
        == {
            ATTR_DEVICE_ID,
            ATTR_HEAT,
            ATTR_VIBRATION,
            ATTR_DURATION_MINUTES,
        }
    )
    assert START_ROUTINE_SCHEMA({ATTR_DEVICE_ID: "dev1"}) == {
        ATTR_DEVICE_ID: "dev1",
        ATTR_HEAT: "low",
        ATTR_VIBRATION: "steady",
        ATTR_DURATION_MINUTES: 15,
    }
    with pytest.raises(probatio.Invalid):
        START_ROUTINE_SCHEMA({ATTR_DEVICE_ID: "dev1", ATTR_DURATION_MINUTES: 17})


def test_config_flow_schemas_match_strings() -> None:
    assert {str(k.schema) for k in _login_schema().schema} == {
        CONF_USERNAME,
        CONF_PASSWORD,
    }
    assert {str(k.schema) for k in _browser_schema().schema} == {CONF_REDIRECT_URL}
    assert {str(k.schema) for k in _offline_schema().schema} == {CONF_OFFLINE_INPUT}
    assert set(STRINGS["config"]["step"]["user"]["data"]) == {CONF_ADDRESS}
    assert "press_wrap_button" in STRINGS["config"]["progress"]
    assert "press_wrap_button" in STRINGS["options"]["progress"]


def test_manifest_and_hacs_conformance() -> None:
    assert list(MANIFEST) == [
        "domain",
        "name",
        *sorted(set(MANIFEST) - {"domain", "name"}),
    ]
    assert MANIFEST["domain"] == DOMAIN == "hyperice_ble"
    assert HACS["name"] == MANIFEST["name"] == "Hyperice BLE"
    version = AwesomeVersion(
        MANIFEST["version"], ensure_strategy=AwesomeVersionStrategy.SEMVER
    )
    assert version.strategy is AwesomeVersionStrategy.SEMVER
    assert AwesomeVersion(HACS["homeassistant"]) <= AwesomeVersion(HA_VERSION)

    info = make_service_info()
    assert [ble_device_matches(m, info) for m in MANIFEST["bluetooth"]] == [True, True]
    other = make_service_info(name="Chest strap", manufacturer_data={})
    assert not any(ble_device_matches(m, other) for m in MANIFEST["bluetooth"])


def test_brand_icons_have_expected_dimensions() -> None:
    brand = INTEGRATION / "brand"
    for filename, expected_px in (("icon.png", 256), ("icon@2x.png", 512)):
        raw = (brand / filename).read_bytes()
        assert raw.startswith(b"\x89PNG\r\n\x1a\n")
        width = int.from_bytes(raw[16:20], "big")
        height = int.from_bytes(raw[20:24], "big")
        assert (width, height) == (expected_px, expected_px)


def test_readme_screenshots_exist_in_light_and_dark_pairs() -> None:
    prose = _outside_code(README)
    images = re.findall(r"!\[[^\]]*\]\(([^()\s]+)\)", prose) + re.findall(
        r'<(?:img|source)\b[^>]*?\b(?:src|srcset)="([^"]+)"', prose
    )
    local = sorted(
        {img for img in images if not img.startswith(("http://", "https://"))}
    )
    assert len(local) == 14
    assert local == sorted(
        f"docs/images/{p.name}" for p in (REPO / "docs" / "images").iterdir()
    )
    light = {img for img in local if img.endswith("-light.png")}
    dark = {img for img in local if img.endswith("-dark.png")}
    assert len(light) == len(dark) == 7
    assert {img.replace("-light.png", "-dark.png") for img in light} == dark
    tags = re.findall(r"<img\b[^>]*>", README)
    assert tags and all(re.search(r'\balt="[^"]+"', tag) for tag in tags)


def test_readme_toc_links_and_entity_tables() -> None:
    for doc in DOCUMENTS:
        text = doc.read_text(encoding="utf-8")
        assert text.startswith("# ") and text.endswith("\n")

    sections = [h for lvl, h in _headings(README) if lvl == 2]
    assert sections[0] == "Contents"
    contents = README.split("\n## Contents\n", 1)[1].split("\n## ", 1)[0]
    listed = re.findall(r"^- \[([^\]]+)\]\(#([^)]+)\)$", contents, re.MULTILINE)
    assert [t for t, _ in listed] == sections[1:]
    assert [a for _, a in listed] == [_anchor(h) for h in sections[1:]]

    documented = {(platform, name) for name, platform, _, _ in README_ENTITIES}
    expected = {(platform, _entity_name(platform, desc)) for platform, desc in ENTITIES}
    assert documented == expected

    # Verify read-only vs control mode entity counts
    ro = SimpleNamespace(control_enabled=False)
    ctl = SimpleNamespace(control_enabled=True)
    assert [d.key for d in SENSORS if d.exists_fn(ro)] != [
        d.key for d in SENSORS if d.exists_fn(ctl)
    ]


@pytest.mark.parametrize(
    "path",
    PUBLISHED_TEXTS,
    ids=lambda p: p.relative_to(REPO).as_posix(),
)
def test_published_files_contain_no_unwanted_words(path: Path) -> None:
    if path.resolve() == Path(__file__).resolve():
        return
    flat = re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))
    found = [m.group(0) for pat in UNWANTED_AS_WRITTEN for m in re.finditer(pat, flat)]
    found.extend(
        m.group(0)
        for pat in UNWANTED_IN_ANY_CASE
        for m in re.finditer(pat, flat, re.IGNORECASE)
    )
    assert not found, f"{path.name}: {found}"


def test_installed_helper_package_is_known() -> None:
    installed = [
        pkg for pkg in HELPER_PACKAGES.values() if metadata.distributions(name=pkg)
    ]
    assert installed

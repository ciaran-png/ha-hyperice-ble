#!/usr/bin/env python3
"""Pre-publish privacy and identifier audit for ha-hyperice-ble.

Exits with status 1 if any file in this repository contains:

1. A raw capture, firmware, IQ, or key file (.jsonl, .pcap, .btsnoop, .bin, .key, ...),
   or any .local-* scratch file.
2. An image with metadata (JPEG EXIF/XMP/IPTC/comment, PNG text/EXIF/time/ICC).
3. A home directory path, a PEM header, a latitude/longitude pair, a private
   LAN or Tailscale IPv4 address, an email address outside noreply placeholders,
   or a .local / .ts.net host name.
4. A Bluetooth or Wi-Fi hardware address outside the placeholder ranges, in
   colon or hyphen notation, or embedded reversed inside a 0x08BA advertisement.
5. A Hyperice Venom serial number that is not a zero-padded placeholder, written
   in plain text or as ASCII hex inside a frame.
6. A device identifier in UUID form other than a Bluetooth base UUID or one of
   the documented Hyperice / Nordic GATT UUID families.
7. Any value listed in the external file given with --private-values.
"""

import argparse
import os
from pathlib import Path
import re
import struct
import sys

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_SUFFIXES = {
    ".apk", ".bin", ".btsnoop", ".cfile", ".crt", ".der", ".elf", ".hex",
    ".iq", ".jsonl", ".key", ".nfc", ".p12", ".pcap", ".pcapng", ".pem",
    ".pfx", ".pklg", ".sigmf-data", ".token", ".xapk",
}  # fmt: skip
UNSUPPORTED_IMAGE_SUFFIXES = {".bmp", ".gif", ".heic", ".tiff", ".webp"}

ALLOWED_ADDRESSES = {
    "00:00:00:00:00:00",
    "00:00:00:00:00:01",
    "a4:b5:c6:d7:e8:f9",
}
ALLOWED_ADDRESS_PREFIXES = ("aa:bb:cc:", "c0:ff:ee:")

TEXT_PATTERNS = [
    (
        "Local user home path",
        re.compile(
            r"(/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+)"
        ),
    ),
    ("PEM certificate or private key", re.compile(r"-----BEGIN [A-Z0-9 ]+-----")),
    (
        "Latitude/longitude pair",
        re.compile(r"[-+]?\d{1,2}\.\d{4,}\s*,\s*[-+]?\d{1,3}\.\d{4,}"),
    ),
    (
        "Private LAN or Tailscale IPv4 address",
        re.compile(
            r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
            r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
            r"|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})\b"
        ),
    ),
    (
        "Local mDNS or Tailscale host name",
        re.compile(r"\b[a-z0-9][a-z0-9-]{1,40}\.(?:local|ts\.net)\b", re.IGNORECASE),
    ),
    (
        "Email address",
        re.compile(
            r"\b[A-Za-z0-9._%+-]+@(?!users\.noreply\.github\.com\b|example\.com\b|\d+x\.(?:png|jpg|jpeg|svg)\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
        ),
    ),
    (
        "Bearer or JWT token",
        re.compile(
            r"\b(?:Bearer\s+[A-Za-z0-9._~+/-]{16,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
        ),
    ),
]

ADDRESS_RE = re.compile(r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.IGNORECASE)
UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
)
BLUETOOTH_BASE_UUID_SUFFIX = "-0000-1000-8000-00805f9b34fb"
ZERO_UUID = "00000000-0000-0000-0000-000000000000"
HYPERICE_PROTOCOL_UUID_RE = re.compile(
    r"^(?:b86900[0-9a-f]{2}-e392-4446-8ee4-ebdacad66d4d"
    r"|6e6900[0-9a-f]{2}-4c2c-a68f-8345-b3cc783fb113"
    r"|31cb45[0-9a-f]{2}-3c31-4e56-8c2b-e8f479d2b056"
    r"|8ec90002-f315-4f60-9fb8-838830daea50)$"
)

HYPERICE_ADV_MAC_RE = re.compile(r"ba08(?:0d|0e)([0-9a-f]{12})", re.IGNORECASE)
HYPERICE_MFG_PAYLOAD_RE = re.compile(
    r"(?<![0-9a-f])(?:0d|0e)([0-9a-f]{12})(?![0-9a-f])", re.IGNORECASE
)

_VENOM_SERIAL = r"(?:VGO|V2|VB|VL|VS)[;:-]?[A-Z0-9]{5,14}"
SERIAL_RE = re.compile(rf"(?<![0-9A-Za-z]){_VENOM_SERIAL}(?![0-9A-Za-z])")
FRAME_SERIAL_RE = re.compile(_VENOM_SERIAL)
PLACEHOLDER_SERIAL_RE = re.compile(r"^(?:VGO|V2|VB|VL|VS)-?0{5,}\d$")
HEX_RUN_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{14,}(?![0-9a-f])", re.IGNORECASE)

PRIVATE_VALUES: set[str] = set()
PNG_FORBIDDEN_CHUNKS = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME", b"iCCP"}
SKIPPED_DIRS = {
    ".git", "__pycache__", ".pytest_cache", ".ruff_cache", "venv", "env", "htmlcov",
}  # fmt: skip
SKIPPED_DIR_PREFIX = ".venv"
SKIPPED_NAMES = {".DS_Store", ".coverage"}


def _name(path: Path) -> str:
    """Return the path relative to ROOT for messages."""
    return str(path.relative_to(ROOT))


def _is_placeholder(address: str) -> bool:
    """Return whether a colon-separated lower-case address is an allowed placeholder."""
    return address in ALLOWED_ADDRESSES or address.startswith(ALLOWED_ADDRESS_PREFIXES)


def _is_skipped(parts: tuple[str, ...]) -> bool:
    """Return whether a path lies in an ignored tooling or cache folder."""
    return any(
        part in SKIPPED_DIRS or part.startswith(SKIPPED_DIR_PREFIX) for part in parts
    )


def check_jpeg_clean(path: Path) -> list[str]:
    """Return the metadata segments found in a JPEG file."""
    data = path.read_bytes()
    if not data.startswith(b"\xff\xd8"):
        return [f"{_name(path)}: invalid JPEG header"]
    issues = []
    pos = 2
    while pos + 4 <= len(data) and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker in (0xD9, 0xDA):
            break
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        payload = data[pos + 4 : pos + 2 + length]
        if marker == 0xE1 and (
            payload.startswith(b"Exif") or b"ns.adobe.com" in payload
        ):
            issues.append(f"{_name(path)}: contains JPEG APP1 EXIF/XMP metadata")
        elif marker == 0xED:
            issues.append(f"{_name(path)}: contains JPEG APP13 IPTC metadata")
        elif marker == 0xFE:
            issues.append(f"{_name(path)}: contains JPEG COM comment segment")
        pos += 2 + length
    return issues


def check_png_clean(path: Path) -> list[str]:
    """Return the metadata chunks found in a PNG file."""
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return [f"{_name(path)}: invalid PNG header"]
    issues = []
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        chunk = data[pos + 4 : pos + 8]
        if chunk in PNG_FORBIDDEN_CHUNKS:
            issues.append(
                f"{_name(path)}: contains PNG {chunk.decode('ascii')} metadata chunk"
            )
        pos += 12 + length
        if chunk == b"IEND":
            break
    return issues


def _check_frame(frame: bytes) -> list[str]:
    """Return the serial identifiers found in decoded hex bytes."""
    return [
        f"Serial number inside a frame -> '{match.group(0)}'"
        for match in FRAME_SERIAL_RE.finditer(frame.decode("latin-1"))
        if not PLACEHOLDER_SERIAL_RE.match(match.group(0))
    ]


def _check_line(line: str) -> list[str]:
    """Return the generic findings for one line of text."""
    found = [
        f"{label} -> '{match.group(0)}'"
        for label, pattern in TEXT_PATTERNS
        if (match := pattern.search(line))
    ]
    found.extend(
        f"Hardware address -> '{match.group(0)}'"
        for match in ADDRESS_RE.finditer(line)
        if not _is_placeholder(match.group(0).lower().replace("-", ":"))
    )
    found.extend(
        f"Serial number -> '{match.group(0)}'"
        for match in SERIAL_RE.finditer(line)
        if not PLACEHOLDER_SERIAL_RE.match(match.group(0))
    )

    compact = re.sub(r"(?<=[0-9a-fA-F]{2})[ :](?=[0-9a-fA-F]{2})", "", line)
    for rx in (HYPERICE_ADV_MAC_RE, HYPERICE_MFG_PAYLOAD_RE):
        for match in rx.finditer(compact):
            be_bytes = bytes.fromhex(match.group(1).lower())[::-1]
            embedded = ":".join(f"{b:02x}" for b in be_bytes)
            if not _is_placeholder(embedded):
                msg = f"Embedded hardware address inside 0x08BA payload -> '{embedded}'"
                if msg not in found:
                    found.append(msg)

    for match in HEX_RUN_RE.finditer(compact):
        run = match.group(0)
        candidates = (run, run[1:-1]) if len(run) % 2 == 0 else (run[:-1], run[1:])
        for digits in candidates:
            if not digits:
                continue
            for issue in _check_frame(bytes.fromhex(digits)):
                if issue not in found:
                    found.append(issue)

    for match in UUID_RE.finditer(line):
        u = match.group(0).lower()
        if (
            u != ZERO_UUID
            and not u.endswith(BLUETOOTH_BASE_UUID_SUFFIX)
            and not HYPERICE_PROTOCOL_UUID_RE.match(u)
        ):
            found.append(f"Device identifier (UUID) -> '{match.group(0)}'")
    return found


def check_text_file(path: Path, check_generic: bool = True) -> list[str]:
    """Return the findings for a text file."""
    issues = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for number, line in enumerate(text.splitlines(), start=1):
        where = f"{_name(path)}:{number}"
        if check_generic:
            issues.extend(f"{where}: {found}" for found in _check_line(line))
        if PRIVATE_VALUES:
            lowered = line.lower()
            compact = re.sub(r"[\s:-]", "", lowered)
            for value in PRIVATE_VALUES:
                rev_mac = (
                    "".join(value[i : i + 2] for i in range(10, -1, -2))
                    if len(value) == 12 and all(c in "0123456789abcdef" for c in value)
                    else None
                )
                if (
                    value in lowered
                    or (len(value) >= 6 and value in compact)
                    or (rev_mac is not None and rev_mac in compact)
                ):
                    issues.append(f"{where}: matched a private value")
                    break
    return issues


def audit() -> tuple[list[str], int]:
    """Check every file in the repository and return the findings."""
    failures: list[str] = []
    checked = 0
    for path in sorted(ROOT.rglob("*")):
        rel_parts = path.relative_to(ROOT).parts
        if path.is_dir() or path.name in SKIPPED_NAMES or _is_skipped(rel_parts):
            continue
        checked += 1
        suffix = path.suffix.lower()
        if any(part.startswith(".local-") for part in rel_parts):
            failures.append(f"{_name(path)}: local scratch file")
        elif suffix in FORBIDDEN_SUFFIXES:
            failures.append(f"{_name(path)}: forbidden file extension '{suffix}'")
        elif suffix in UNSUPPORTED_IMAGE_SUFFIXES:
            failures.append(f"{_name(path)}: use a metadata-free PNG or JPEG instead")
        elif "secret" in path.name.lower() and path.name != Path(__file__).name:
            failures.append(f"{_name(path)}: file name contains 'secret'")
        elif suffix in (".jpg", ".jpeg"):
            failures.extend(check_jpeg_clean(path))
        elif suffix == ".png":
            failures.extend(check_png_clean(path))
        else:
            is_self = path.resolve() == Path(__file__).resolve()
            failures.extend(check_text_file(path, check_generic=not is_self))
    return failures, checked


def main() -> int:
    """Run the audit from the command line."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--private-values",
        default=os.environ.get("AUDIT_PRIVATE_VALUES"),
        help="file kept OUTSIDE the repository, one private value per line",
    )
    args = parser.parse_args()
    if args.private_values:
        values = Path(args.private_values).expanduser().resolve()
        if ROOT in values.parents or values == ROOT:
            print(
                "the private-values file must live outside the repository",
                file=sys.stderr,
            )
            return 2
        for raw_line in values.read_text(encoding="utf-8").splitlines():
            cleaned = raw_line.strip().lower()
            if len(cleaned) >= 4:
                PRIVATE_VALUES.add(cleaned)
                compact = re.sub(r"[\s:-]", "", cleaned)
                if len(compact) >= 6:
                    PRIVATE_VALUES.add(compact)
    else:
        print(
            "note: no --private-values file given; only generic patterns are checked",
            file=sys.stderr,
        )

    failures, checked = audit()
    if failures:
        print(
            f"AUDIT FAILED ({len(failures)} issue(s) across {checked} files):",
            file=sys.stderr,
        )
        for failure in failures:
            print(f"  [FAIL] {failure}", file=sys.stderr)
        return 1
    print(
        f"AUDIT PASSED: {checked} files, {len(PRIVATE_VALUES)} private values checked."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

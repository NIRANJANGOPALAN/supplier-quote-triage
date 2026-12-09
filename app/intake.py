"""Read a hand-transcribed quote CSV. No pricing rules live here."""

from __future__ import annotations

import csv
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SEED = DATA / "quotes.csv"
CURRENT = DATA / "current.csv"

MAX_BYTES = 1_000_000
MAX_ROWS = 500

REQUIRED_COLUMNS = [
    "supplier",
    "quote_date",
    "item",
    "quoted",
    "description",
    "qty",
    "raw_rate",
    "rate_basis",
    "gst",
    "stated_amount",
    "make",
    "designation",
    "nlgi",
    "lithium_complex",
    "validity_days",
    "delivery_days",
    "freight",
    "freight_pct",
    "payment",
    "price_firm",
]


def active_path() -> Path:
    return CURRENT if CURRENT.exists() else SEED


def decode_csv(raw: bytes) -> str:
    if not raw or not raw.strip():
        raise ValueError("The file is empty.")
    if len(raw) > MAX_BYTES:
        raise ValueError("The file is larger than 1 MB.")
    if raw.startswith(b"PK\x03\x04"):
        raise ValueError("This is an Excel workbook. Save the sheet as CSV UTF-8 and upload that.")
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("Could not read the file as text. Save it as CSV UTF-8.")


def parse_csv(raw: bytes) -> tuple[list[str], list[dict[str, str]]]:
    text = decode_csv(raw)
    first = text.lstrip("\ufeff").splitlines()[0] if text.strip() else ""
    if not first.strip():
        raise ValueError("The CSV has no header row.")
    delimiter = ";" if first.count(";") > first.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise ValueError("The CSV has no header row.")

    fields = [(name or "").strip() for name in reader.fieldnames]
    if any(name == "" for name in fields):
        raise ValueError("The header has a blank column name.")
    if len(fields) != len(set(fields)):
        raise ValueError("The header has a repeated column name.")

    missing = [column for column in REQUIRED_COLUMNS if column not in fields]
    if missing:
        raise ValueError("Missing columns: " + ", ".join(missing))

    rows: list[dict[str, str]] = []
    for line_no, row in enumerate(reader, start=2):
        cleaned = {key: (row.get(key) or "").strip() for key in fields}
        if not any(cleaned.values()):
            continue
        if not cleaned.get("supplier"):
            raise ValueError(f"Row {line_no} has no supplier.")
        if not cleaned.get("item"):
            raise ValueError(f"Row {line_no} has no item.")
        rows.append(cleaned)
        if len(rows) > MAX_ROWS:
            raise ValueError(f"Upload at most {MAX_ROWS} lines.")

    if not rows:
        raise ValueError("The CSV has a header but no quote lines.")
    return fields, rows


def load_active() -> tuple[list[str], list[dict[str, str]], str]:
    path = active_path()
    if not path.exists():
        raise ValueError("Upload a CSV to begin.")
    columns, rows = parse_csv(path.read_bytes())
    label = "Uploaded CSV" if path == CURRENT else "Seed CSV, transcribed from the five replies"
    return columns, rows, label


def store_upload(raw: bytes, filename: str) -> tuple[list[str], list[dict[str, str]]]:
    suffix = Path(filename or "").suffix.lower()
    if suffix != ".csv":
        raise ValueError("Upload a .csv file. In Excel, use Save As and choose CSV UTF-8.")
    columns, rows = parse_csv(raw)
    DATA.mkdir(parents=True, exist_ok=True)
    CURRENT.write_bytes(raw)
    return columns, rows


def restore_seed() -> None:
    if CURRENT.exists():
        CURRENT.unlink()


def line_summary(rows: list[dict[str, str]]) -> dict[str, int]:
    suppliers = dict.fromkeys(row.get("supplier", "") for row in rows if row.get("supplier"))
    quoted = sum(1 for row in rows if row.get("quoted", "").lower() == "yes")
    return {
        "line_count": len(rows),
        "supplier_count": len(suppliers),
        "quoted_count": quoted,
    }

"""Turn transcribed quote rows into a comparable ex-GST price and a flag list.

The comparison basis is INR per assembly, bearing, or pail, excluding GST.
A per-metre hose rate is multiplied by 2 metres. A per-10 rate is divided by 10.
A GST-inclusive rate is divided by 1.18. Estimated freight stays off that price.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

APPROVED_MAKES = ("SKF", "FAG", "NSK", "Timken")
HOSE_LENGTH_M = Decimal("2")
GST_RATE = Decimal("1.18")
MIN_VALIDITY_DAYS = Decimal("30")
MAX_DELIVERY_DAYS = Decimal("21")
RUPEE = Decimal("1")
PRINTED_TOTAL = re.compile(r"printed total\s+([0-9][0-9,]*)", re.IGNORECASE)


@dataclass(frozen=True)
class Flag:
    severity: str
    code: str
    supplier: str
    item: str
    message: str
    evidence: str = ""


# A phrase from the transcribed reply, shown under the flag it supports.
# This is a fixed wording check, not a model.
REPLY_PHRASES: dict[str, re.Pattern[str]] = {
    "per_metre": re.compile(r"per metre", re.IGNORECASE),
    "per_10": re.compile(r"per 10(?:\s+pcs)?", re.IGNORECASE),
    "gst_inclusive": re.compile(r"includes GST|incl\.?\s*GST", re.IGNORECASE),
    "freight_estimated": re.compile(r"ex-works|freight extra|about \d+%", re.IGNORECASE),
    "freight_for_destination": re.compile(r"FOR destination", re.IGNORECASE),
    "no_bid": re.compile(r"do not deal in", re.IGNORECASE),
    "ocr_rate": re.compile(r"3,99O"),
    "delivery_late": re.compile(r"5 weeks", re.IGNORECASE),
    "quote_total_mismatch": re.compile(r"printed total\s+[0-9][0-9,]*", re.IGNORECASE),
    "make_not_approved": re.compile(r"TQ make", re.IGNORECASE),
    "bore_not_tapered": re.compile(r"22320 CC/W33", re.IGNORECASE),
    "nlgi_mismatch": re.compile(r"NLGI 3", re.IGNORECASE),
    "payment_advance": re.compile(r"100% advance", re.IGNORECASE),
    "price_not_firm": re.compile(r"price revision|fluctuat\w*", re.IGNORECASE),
    "complex_unstated": re.compile(r"lithium EP 2|unless otherwise", re.IGNORECASE),
}


@dataclass
class Line:
    item: str
    supplier: str
    description: str
    qty: Decimal | None
    raw_rate: Decimal | None
    basis: str
    gst: str
    ex_gst_unit: Decimal | None
    extended_ex_gst: Decimal | None
    est_delivered: Decimal | None
    spec: str
    commercial: str
    comparable: bool
    lowest: bool = False


def parse_decimal(value: str | None) -> Decimal | None:
    text = (value or "").strip().replace(",", "").replace(" ", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def format_inr(value: Decimal | None) -> str:
    if value is None:
        return ""
    quantized = value.quantize(RUPEE, rounding=ROUND_HALF_UP)
    negative = quantized < 0
    digits = str(abs(int(quantized)))
    if len(digits) <= 3:
        grouped = digits
    else:
        head, tail = digits[:-3], digits[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.append(head[-2:])
            head = head[:-2]
        if head:
            groups.append(head)
        grouped = ",".join(reversed(groups)) + "," + tail
    return f"-{grouped}" if negative else grouped


def evaluate(rows: list[dict[str, str]]) -> tuple[list[Line], list[Flag]]:
    flags: list[Flag] = []
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        grouped.setdefault(row.get("supplier", ""), []).append(row)

    commercial_ok: dict[str, bool] = {}
    for supplier, group in grouped.items():
        commercial_ok[supplier] = _review_supplier(supplier, group, flags)

    lines = [_review_line(row, commercial_ok.get(row.get("supplier", ""), False), flags) for row in rows]
    _add_clear_flags(grouped, flags)
    flags = _attach_reply_words(rows, flags)
    _mark_lowest(lines)
    lines.sort(key=lambda line: (_item_sort(line.item), line.supplier))
    severity_order = {"high": 0, "check": 1, "clear": 2}
    flags.sort(key=lambda flag: (severity_order.get(flag.severity, 9), flag.supplier, flag.item, flag.code))
    return lines, flags


def present(lines: list[Line], flags: list[Flag]) -> dict:
    return {
        "lines": [_present_line(line) for line in lines],
        "flags": [
            {
                "severity": flag.severity,
                "label": {"high": "High", "check": "Check", "clear": "Clear"}.get(flag.severity, "Check"),
                "supplier": flag.supplier,
                "item": flag.item,
                "message": flag.message,
                "evidence": flag.evidence,
            }
            for flag in flags
        ],
        "high_count": sum(1 for flag in flags if flag.severity == "high"),
        "check_count": sum(1 for flag in flags if flag.severity == "check"),
        "clear_count": sum(1 for flag in flags if flag.severity == "clear"),
    }


def _item_sort(item: str) -> tuple[int, str]:
    return (int(item), "") if item.isdigit() else (999, item)


def _add_clear_flags(grouped: dict[str, list[dict[str, str]]], flags: list[Flag]) -> None:
    """A clear flag is a check that passed, not a pass mark on every rule."""
    troubled = {flag.supplier for flag in flags if flag.severity != "clear"}
    for supplier, group in grouped.items():
        checked = 0
        matched = 0
        for row in group:
            if not _quoted(row):
                continue
            stated = parse_decimal(row.get("stated_amount"))
            qty = parse_decimal(row.get("qty"))
            unit = _price_before_gst(row)
            if stated is None or qty is None or unit is None:
                continue
            checked += 1
            if abs(qty * unit - stated) <= RUPEE:
                matched += 1
        amounts_match = checked > 0 and matched == checked
        if supplier not in troubled:
            detail = " The line amounts match quantity times the rate." if amounts_match else ""
            _add(
                flags,
                "clear",
                "clean_quote",
                supplier,
                "",
                f"Nothing to check.{detail} The quote meets the RFQ.",
            )
            continue
        if amounts_match:
            _add(
                flags,
                "clear",
                "amounts_match",
                supplier,
                "",
                "The line amounts match quantity times the rate.",
            )


def _price_before_gst(row: dict[str, str]) -> Decimal | None:
    raw = parse_decimal(row.get("raw_rate"))
    if raw is None:
        return None
    basis = (row.get("rate_basis") or "").strip().lower()
    item = (row.get("item") or "").strip()
    if basis == "per_each":
        return raw
    if basis == "per_metre" and item == "1":
        return raw * HOSE_LENGTH_M
    if basis == "per_10":
        return raw / Decimal("10")
    return None


def _quoted(row: dict[str, str]) -> bool:
    return row.get("quoted", "").strip().lower() == "yes"


def _attach_reply_words(rows: list[dict[str, str]], flags: list[Flag]) -> list[Flag]:
    """Quote the reply sentence that contains the phrase behind a flag."""
    attached: list[Flag] = []
    for flag in flags:
        pattern = REPLY_PHRASES.get(flag.code)
        evidence = ""
        if pattern is not None:
            notes, descriptions = _reply_parts(rows, flag.supplier, flag.item)
            evidence = _quote_phrase(" ".join(notes), pattern) or _quote_phrase(" ".join(descriptions), pattern)
        attached.append(Flag(flag.severity, flag.code, flag.supplier, flag.item, flag.message, evidence))
    return attached


def _reply_parts(rows: list[dict[str, str]], supplier: str, item: str) -> tuple[list[str], list[str]]:
    notes: list[str] = []
    descriptions: list[str] = []
    for row in rows:
        if row.get("supplier", "") != supplier:
            continue
        if item and (row.get("item") or "").strip() != item:
            continue
        note = (row.get("source_note") or "").strip()
        description = (row.get("description") or "").strip()
        if note:
            notes.append(note)
        if description:
            descriptions.append(description)
    return notes, descriptions


def _quote_phrase(text: str, pattern: re.Pattern[str]) -> str:
    match = pattern.search(text)
    if match is None:
        return ""
    start = text.rfind(".", 0, match.start())
    end = text.find(".", match.end())
    clause = text[start + 1 : end if end != -1 else len(text)]
    clause = " ".join(clause.split()).strip(" \"")
    if len(clause) > 160:
        clause = clause[:157].rstrip() + "..."
    return clause


def _add(flags: list[Flag], severity: str, code: str, supplier: str, item: str, message: str) -> None:
    flags.append(Flag(severity, code, supplier, item, message))


def _review_supplier(supplier: str, group: list[dict[str, str]], flags: list[Flag]) -> bool:
    head = group[0]
    ok = True
    term_fields = ("validity_days", "delivery_days", "freight", "freight_pct", "payment", "price_firm")
    for field in term_fields:
        values = {(row.get(field) or "").strip() for row in group}
        if len(values) > 1:
            ok = False
            _add(
                flags,
                "high",
                "terms_inconsistent",
                supplier,
                "",
                f"{field.replace('_', ' ')} is not the same on every line of this quote.",
            )

    validity = parse_decimal(head.get("validity_days"))
    if validity is None:
        ok = False
        _add(flags, "high", "validity_missing", supplier, "", "Validity is missing. The RFQ requires at least 30 days.")
    elif validity < MIN_VALIDITY_DAYS:
        ok = False
        _add(
            flags,
            "high",
            "validity_short",
            supplier,
            "",
            f"Validity is {format_inr(validity)} days from the quote date. The RFQ requires at least 30 days.",
        )

    delivery = parse_decimal(head.get("delivery_days"))
    if delivery is None:
        ok = False
        _add(flags, "high", "delivery_missing", supplier, "", "Delivery time is missing. The RFQ requires delivery within 21 days.")
    elif delivery > MAX_DELIVERY_DAYS:
        ok = False
        weeks = _weeks_note(group)
        _add(
            flags,
            "high",
            "delivery_late",
            supplier,
            "",
            f"Delivery is {format_inr(delivery)} days{weeks}. The RFQ requires delivery within 21 days.",
        )

    freight = (head.get("freight") or "").strip().lower()
    if freight == "included":
        if any("for destination" in (row.get("source_note") or "").lower() for row in group):
            _add(
                flags,
                "check",
                "freight_for_destination",
                supplier,
                "",
                "Freight is treated as included because the reply says FOR destination. Confirm that destination is the mine stores.",
            )
    elif freight == "estimated":
        ok = False
        pct = parse_decimal(head.get("freight_pct"))
        pct_text = f", about {format_inr(pct)}% of basic" if pct is not None else ""
        _add(
            flags,
            "high",
            "freight_estimated",
            supplier,
            "",
            f"Freight is ex-works and extra at actuals{pct_text}. That delivered cost is an estimate, not a firm price.",
        )
    else:
        ok = False
        _add(
            flags,
            "high",
            "freight_excluded",
            supplier,
            "",
            "Freight is not included. The RFQ asks for a delivered price to the mine stores.",
        )

    if (head.get("price_firm") or "").strip().lower() != "yes":
        ok = False
        if any("revision" in (row.get("source_note") or "").lower() for row in group):
            message = "The attached terms allow the price to be revised on the PO date, so the quote is not firm."
        else:
            message = "The quote is not firm. The RFQ asks for a firm price."
        _add(flags, "high", "price_not_firm", supplier, "", message)

    payment = (head.get("payment") or "").strip().lower()
    if payment == "advance_100":
        ok = False
        _add(
            flags,
            "high",
            "payment_advance",
            supplier,
            "",
            "Payment is 100% advance. The RFQ asks for 30 days from receipt.",
        )
    elif payment == "net_30":
        _add(
            flags,
            "check",
            "payment_not_from_receipt",
            supplier,
            "",
            "Payment says 30 days and does not say from receipt.",
        )
    elif payment != "net_30_from_receipt":
        ok = False
        _add(
            flags,
            "high",
            "payment_other",
            supplier,
            "",
            "Payment does not match 30 days from receipt.",
        )

    _review_printed_total(supplier, group, flags)
    return ok


def _weeks_note(group: list[dict[str, str]]) -> str:
    if any("5 weeks" in (row.get("source_note") or "").lower() for row in group):
        return " (the reply says 5 weeks)"
    return ""


def _review_printed_total(supplier: str, group: list[dict[str, str]], flags: list[Flag]) -> None:
    stated_values: list[Decimal] = []
    for row in group:
        explicit = parse_decimal(row.get("stated_quote_total"))
        if explicit is not None:
            stated_values.append(explicit)
            continue
        match = PRINTED_TOTAL.search(row.get("source_note") or "")
        if match:
            parsed = parse_decimal(match.group(1))
            if parsed is not None:
                stated_values.append(parsed)
    if not stated_values:
        return
    if len(set(stated_values)) > 1:
        _add(flags, "high", "quote_total_mismatch", supplier, "", "The quote gives more than one printed total.")
        return

    quoted_rows = [row for row in group if _quoted(row)]
    stated_lines = [parse_decimal(row.get("stated_amount")) for row in quoted_rows]
    if stated_lines and all(amount is not None for amount in stated_lines):
        line_sum = sum(stated_lines, Decimal("0"))
        basis = "line amounts"
    else:
        return

    printed = stated_values[0]
    if abs(printed - line_sum) > RUPEE:
        _add(
            flags,
            "high",
            "quote_total_mismatch",
            supplier,
            "",
            f"Printed total is {format_inr(printed)}. The {basis} add up to {format_inr(line_sum)}.",
        )


def _review_line(row: dict[str, str], commercial_ok: bool, flags: list[Flag]) -> Line:
    supplier = row.get("supplier", "")
    item = (row.get("item") or "").strip()
    commercial = "Meets terms" if commercial_ok else "Does not meet terms"
    qty = parse_decimal(row.get("qty"))
    raw = parse_decimal(row.get("raw_rate"))
    basis = (row.get("rate_basis") or "").strip().lower()
    gst = (row.get("gst") or "").strip().lower()

    if not _quoted(row):
        _add(flags, "high", "no_bid", supplier, item, "No bid for this item.")
        return _line(row, qty, raw, None, None, "No bid", commercial, False)

    unit_before_gst = _unit_before_gst(row, flags, supplier, item, raw, basis)
    ex_gst = _remove_gst(row, flags, supplier, item, unit_before_gst, gst)
    extended = ex_gst * qty if ex_gst is not None and qty is not None else None
    _check_stated_amount(row, flags, supplier, item, qty, unit_before_gst)
    _check_ocr(row, flags, supplier, item, qty, raw)
    spec_ok, spec = _review_spec(row, flags, supplier, item)
    freight = (row.get("freight") or "").strip().lower()
    est_delivered = None
    if extended is not None and freight == "estimated":
        pct = parse_decimal(row.get("freight_pct"))
        if pct is not None:
            est_delivered = (extended * (Decimal("1") + pct / Decimal("100"))).quantize(RUPEE, rounding=ROUND_HALF_UP)

    comparable = ex_gst is not None and spec_ok and commercial_ok
    return _line(row, qty, raw, ex_gst, extended, spec, commercial, comparable, est_delivered)


def _line(
    row: dict[str, str],
    qty: Decimal | None,
    raw: Decimal | None,
    ex_gst: Decimal | None,
    extended: Decimal | None,
    spec: str,
    commercial: str,
    comparable: bool,
    est_delivered: Decimal | None = None,
) -> Line:
    return Line(
        item=(row.get("item") or "").strip(),
        supplier=row.get("supplier", ""),
        description=row.get("description", ""),
        qty=qty,
        raw_rate=raw,
        basis=(row.get("rate_basis") or "").strip().lower(),
        gst=(row.get("gst") or "").strip().lower(),
        ex_gst_unit=ex_gst.quantize(RUPEE, rounding=ROUND_HALF_UP) if ex_gst is not None else None,
        extended_ex_gst=extended.quantize(RUPEE, rounding=ROUND_HALF_UP) if extended is not None else None,
        est_delivered=est_delivered,
        spec=spec,
        commercial=commercial,
        comparable=comparable,
    )


def _unit_before_gst(
    row: dict[str, str],
    flags: list[Flag],
    supplier: str,
    item: str,
    raw: Decimal | None,
    basis: str,
) -> Decimal | None:
    if raw is None:
        _add(flags, "high", "rate_missing", supplier, item, "This line is quoted and the rate is blank.")
        return None
    if basis == "per_each":
        return raw
    if basis == "per_metre":
        if item != "1":
            _add(flags, "high", "per_metre", supplier, item, "The rate is per metre and this item is not the 2 metre hose.")
            return None
        each = raw * HOSE_LENGTH_M
        _add(
            flags,
            "high",
            "per_metre",
            supplier,
            item,
            f"Rate {format_inr(raw)} is per metre. A 2 metre assembly is {format_inr(each)} before GST.",
        )
        return each
    if basis == "per_10":
        each = raw / Decimal("10")
        _add(
            flags,
            "high",
            "per_10",
            supplier,
            item,
            f"Rate {format_inr(raw)} is per 10 pieces. The each price is {format_inr(each)} before GST.",
        )
        return each
    _add(flags, "high", "basis_unknown", supplier, item, "The rate basis is missing, so this price cannot be compared.")
    return None


def _remove_gst(
    row: dict[str, str],
    flags: list[Flag],
    supplier: str,
    item: str,
    unit_before_gst: Decimal | None,
    gst: str,
) -> Decimal | None:
    if unit_before_gst is None:
        return None
    if gst == "exclusive":
        return unit_before_gst
    if gst == "inclusive":
        ex_gst = unit_before_gst / GST_RATE
        _add(
            flags,
            "high",
            "gst_inclusive",
            supplier,
            item,
            f"GST is included in the rate of {format_inr(unit_before_gst)}. "
            f"The ex-GST price is {format_inr(ex_gst)}. Do not add 18% again.",
        )
        return ex_gst
    _add(flags, "high", "gst_unknown", supplier, item, "GST basis is missing, so this price cannot be compared.")
    return None


def _check_stated_amount(
    row: dict[str, str],
    flags: list[Flag],
    supplier: str,
    item: str,
    qty: Decimal | None,
    unit_before_gst: Decimal | None,
) -> None:
    stated = parse_decimal(row.get("stated_amount"))
    if stated is None or qty is None or unit_before_gst is None:
        return
    expected = qty * unit_before_gst
    if abs(expected - stated) > RUPEE:
        _add(
            flags,
            "high",
            "stated_amount_mismatch",
            supplier,
            item,
            f"Stated amount {format_inr(stated)} does not match quantity times the rate, {format_inr(expected)}.",
        )


def _check_ocr(
    row: dict[str, str],
    flags: list[Flag],
    supplier: str,
    item: str,
    qty: Decimal | None,
    raw: Decimal | None,
) -> None:
    note = row.get("source_note") or ""
    if "3,99O" not in note and "3,99o" not in note:
        return
    stated = parse_decimal(row.get("stated_amount"))
    confirmed = qty is not None and raw is not None and stated is not None and abs(qty * raw - stated) <= RUPEE
    if confirmed:
        _add(
            flags,
            "check",
            "ocr_rate",
            supplier,
            item,
            f"The scan shows 3,99O. The rate is entered as {format_inr(raw)} because "
            f"{format_inr(qty)} × {format_inr(raw)} = {format_inr(stated)}.",
        )
        return
    _add(
        flags,
        "high",
        "ocr_rate_unconfirmed",
        supplier,
        item,
        "The scan shows 3,99O and the stated amount does not confirm the entered rate.",
    )


def _review_spec(row: dict[str, str], flags: list[Flag], supplier: str, item: str) -> tuple[bool, str]:
    if item == "2":
        return _review_bearing(row, flags, supplier, item)
    if item == "3":
        return _review_grease(row, flags, supplier, item)
    if item == "1":
        return True, "Meets spec"
    _add(flags, "high", "unknown_item", supplier, item, "This item number is not on the RFQ.")
    return False, "Does not meet spec"


def _review_bearing(row: dict[str, str], flags: list[Flag], supplier: str, item: str) -> tuple[bool, str]:
    ok = True
    make = (row.get("make") or "").strip()
    if make.lower() not in {name.lower() for name in APPROVED_MAKES}:
        ok = False
        shown = make or "not stated"
        _add(
            flags,
            "high",
            "make_not_approved",
            supplier,
            item,
            f"Make {shown} is not approved. Approved makes are SKF, FAG, NSK, and Timken.",
        )
    designation = (row.get("designation") or "").strip()
    upper = designation.upper()
    if "CC" in upper or "W33" in upper:
        ok = False
        _add(
            flags,
            "high",
            "bore_not_tapered",
            supplier,
            item,
            f"Designation {designation} is a cylindrical-bore bearing. The RFQ asks for 22320 EK, tapered bore.",
        )
    elif "EK" not in upper:
        ok = False
        shown = designation or "not stated"
        _add(
            flags,
            "high",
            "designation_not_ek",
            supplier,
            item,
            f"Designation {shown} does not say EK. The RFQ asks for tapered bore 22320 EK.",
        )
    return ok, "Meets spec" if ok else "Does not meet spec"


def _review_grease(row: dict[str, str], flags: list[Flag], supplier: str, item: str) -> tuple[bool, str]:
    ok = True
    check = False
    nlgi = (row.get("nlgi") or "").strip()
    if nlgi != "2":
        ok = False
        if nlgi:
            _add(flags, "high", "nlgi_mismatch", supplier, item, f"NLGI grade is {nlgi}. The RFQ asks for grade 2.")
        else:
            _add(flags, "high", "nlgi_missing", supplier, item, "NLGI grade is not stated. The RFQ asks for grade 2.")
    complex_grease = (row.get("lithium_complex") or "").strip().lower()
    if complex_grease == "yes":
        pass
    elif complex_grease in {"", "unstated"}:
        check = True
        _add(
            flags,
            "check",
            "complex_unstated",
            supplier,
            item,
            "The reply does not say lithium complex. Confirm the grease before using this price.",
        )
    else:
        ok = False
        _add(flags, "high", "complex_no", supplier, item, "The grease is not lithium complex.")
    if not ok:
        return False, "Does not meet spec"
    if check:
        return False, "Confirm spec"
    return True, "Meets spec"


def _mark_lowest(lines: list[Line]) -> None:
    by_item: dict[str, list[Line]] = {}
    for line in lines:
        if line.comparable and line.ex_gst_unit is not None:
            by_item.setdefault(line.item, []).append(line)
    for group in by_item.values():
        lowest = min(line.ex_gst_unit for line in group if line.ex_gst_unit is not None)
        for line in group:
            line.lowest = line.ex_gst_unit == lowest


def _present_line(line: Line) -> dict[str, str]:
    return {
        "item": line.item,
        "supplier": line.supplier,
        "description": line.description,
        "qty": format_inr(line.qty),
        "raw_rate": format_inr(line.raw_rate),
        "basis": line.basis.replace("_", " ") if line.basis else "",
        "gst": line.gst,
        "ex_gst_unit": format_inr(line.ex_gst_unit),
        "extended": format_inr(line.extended_ex_gst),
        "est_delivered": format_inr(line.est_delivered),
        "spec": line.spec,
        "commercial": line.commercial,
        "comparable": "Yes" if line.comparable else "No",
        "lowest": "Lowest" if line.lowest else "",
        "lowest_row": "yes" if line.lowest else "",
    }

import unittest

from app.intake import SEED, parse_csv
from app.normalize import evaluate


def seed_rows():
    _columns, rows = parse_csv(SEED.read_bytes())
    return rows


def find_line(lines, supplier, item):
    matches = [line for line in lines if supplier in line.supplier and line.item == item]
    if len(matches) != 1:
        raise AssertionError(f"Expected one line for {supplier} item {item}, found {len(matches)}")
    return matches[0]


def codes_for(flags, supplier, item=None):
    found = []
    for flag in flags:
        if supplier not in flag.supplier:
            continue
        if item is not None and flag.item != item:
            continue
        found.append(flag.code)
    return found


class ComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lines, cls.flags = evaluate(seed_rows())

    def test_apex_is_the_clean_control(self):
        hose, bearing, grease = (find_line(self.lines, "Apex", item) for item in ("1", "2", "3"))
        self.assertEqual(hose.ex_gst_unit, 3850)
        self.assertEqual(hose.extended_ex_gst, 462000)
        self.assertEqual(bearing.ex_gst_unit, 14200)
        self.assertEqual(bearing.extended_ex_gst, 568000)
        self.assertEqual(grease.ex_gst_unit, 9800)
        self.assertEqual(grease.extended_ex_gst, 588000)
        for line in (hose, bearing, grease):
            self.assertTrue(line.comparable)
            self.assertEqual(line.spec, "Meets spec")
            self.assertEqual(line.commercial, "Meets terms")
        self.assertEqual(codes_for(self.flags, "Apex"), ["clean_quote"])
        apex_flag = next(flag for flag in self.flags if "Apex" in flag.supplier)
        self.assertEqual(apex_flag.severity, "clear")

    def test_bharat_unit_traps_are_converted_and_not_comparable(self):
        hose = find_line(self.lines, "Bharat", "1")
        bearing = find_line(self.lines, "Bharat", "2")
        grease = find_line(self.lines, "Bharat", "3")
        self.assertEqual(hose.ex_gst_unit, 3900)
        self.assertEqual(hose.extended_ex_gst, 468000)
        self.assertEqual(bearing.ex_gst_unit, 13800)
        self.assertEqual(bearing.extended_ex_gst, 552000)
        self.assertEqual(grease.ex_gst_unit, 9400)
        self.assertFalse(any(line.comparable for line in (hose, bearing, grease)))
        self.assertIn("per_metre", codes_for(self.flags, "Bharat", "1"))
        self.assertIn("per_10", codes_for(self.flags, "Bharat", "2"))
        self.assertIn("freight_estimated", codes_for(self.flags, "Bharat", ""))
        self.assertIn("validity_short", codes_for(self.flags, "Bharat", ""))
        self.assertIn("complex_unstated", codes_for(self.flags, "Bharat", "3"))

    def test_reading_bharat_hose_as_per_each_keeps_1950(self):
        rows = seed_rows()
        for row in rows:
            if "Bharat" in row["supplier"] and row["item"] == "1":
                row["rate_basis"] = "per_each"
        lines, flags = evaluate(rows)
        hose = find_line(lines, "Bharat", "1")
        self.assertEqual(hose.ex_gst_unit, 1950)
        self.assertNotIn("per_metre", codes_for(flags, "Bharat", "1"))

    def test_kalinga_gst_and_blank_grease(self):
        hose = find_line(self.lines, "Kalinga", "1")
        bearing = find_line(self.lines, "Kalinga", "2")
        grease = find_line(self.lines, "Kalinga", "3")
        self.assertEqual(hose.ex_gst_unit, 3700)
        self.assertEqual(bearing.ex_gst_unit, 12500)
        self.assertEqual(bearing.extended_ex_gst, 500000)
        self.assertIsNone(grease.ex_gst_unit)
        self.assertNotEqual(grease.ex_gst_unit, 0)
        self.assertTrue(hose.comparable)
        self.assertTrue(bearing.comparable)
        self.assertFalse(grease.comparable)
        self.assertIn("gst_inclusive", codes_for(self.flags, "Kalinga", "2"))
        self.assertIn("no_bid", codes_for(self.flags, "Kalinga", "3"))

    def test_treating_kalinga_bearing_as_ex_gst_keeps_14750(self):
        rows = seed_rows()
        for row in rows:
            if "Kalinga" in row["supplier"] and row["item"] == "2":
                row["gst"] = "exclusive"
        lines, flags = evaluate(rows)
        bearing = find_line(lines, "Kalinga", "2")
        self.assertEqual(bearing.ex_gst_unit, 14750)
        self.assertNotIn("gst_inclusive", codes_for(flags, "Kalinga", "2"))

    def test_sunrise_ocr_total_and_late_delivery(self):
        hose = find_line(self.lines, "Sunrise", "1")
        bearing = find_line(self.lines, "Sunrise", "2")
        grease = find_line(self.lines, "Sunrise", "3")
        self.assertEqual(hose.ex_gst_unit, 3990)
        self.assertEqual(hose.extended_ex_gst, 478800)
        self.assertEqual(bearing.ex_gst_unit, 13950)
        self.assertEqual(grease.ex_gst_unit, 9650)
        self.assertTrue(all(line.spec == "Meets spec" for line in (hose, bearing, grease)))
        self.assertFalse(any(line.comparable for line in (hose, bearing, grease)))
        self.assertIn("ocr_rate", codes_for(self.flags, "Sunrise", "1"))
        ocr = next(flag for flag in self.flags if flag.code == "ocr_rate")
        self.assertIn("3,99O", ocr.evidence)
        self.assertIn("delivery_late", codes_for(self.flags, "Sunrise", ""))
        self.assertIn("quote_total_mismatch", codes_for(self.flags, "Sunrise", ""))
        self.assertIn("amounts_match", codes_for(self.flags, "Sunrise", ""))
        total = next(flag for flag in self.flags if flag.code == "quote_total_mismatch")
        self.assertIn("15,61,800", total.message)
        self.assertIn("16,15,800", total.message)

    def test_unconfirmed_ocr_digit_is_a_high_flag(self):
        rows = seed_rows()
        for row in rows:
            if "Sunrise" in row["supplier"] and row["item"] == "1":
                row["raw_rate"] = "3991"
        _lines, flags = evaluate(rows)
        self.assertIn("ocr_rate_unconfirmed", codes_for(flags, "Sunrise", "1"))
        self.assertIn("stated_amount_mismatch", codes_for(flags, "Sunrise", "1"))

    def test_meridian_low_prices_are_not_comparable(self):
        hose = find_line(self.lines, "Meridian", "1")
        bearing = find_line(self.lines, "Meridian", "2")
        grease = find_line(self.lines, "Meridian", "3")
        self.assertEqual(hose.ex_gst_unit, 3600)
        self.assertEqual(bearing.ex_gst_unit, 9900)
        self.assertEqual(grease.ex_gst_unit, 8700)
        self.assertFalse(any(line.comparable for line in (hose, bearing, grease)))
        self.assertEqual(bearing.spec, "Does not meet spec")
        self.assertIn("make_not_approved", codes_for(self.flags, "Meridian", "2"))
        make = next(flag for flag in self.flags if flag.code == "make_not_approved")
        self.assertIn("TQ make", make.evidence)
        self.assertIn("bore_not_tapered", codes_for(self.flags, "Meridian", "2"))
        self.assertIn("nlgi_mismatch", codes_for(self.flags, "Meridian", "3"))
        self.assertIn("payment_advance", codes_for(self.flags, "Meridian", ""))
        self.assertIn("price_not_firm", codes_for(self.flags, "Meridian", ""))
        self.assertFalse(bearing.lowest)
        self.assertFalse(hose.lowest)

    def test_lowest_comparable_price_ignores_non_comparable_lines(self):
        self.assertTrue(find_line(self.lines, "Kalinga", "1").lowest)
        self.assertTrue(find_line(self.lines, "Kalinga", "2").lowest)
        self.assertTrue(find_line(self.lines, "Apex", "3").lowest)
        self.assertFalse(find_line(self.lines, "Apex", "1").lowest)
        self.assertFalse(find_line(self.lines, "Apex", "2").lowest)
        self.assertFalse(find_line(self.lines, "Meridian", "1").lowest)


if __name__ == "__main__":
    unittest.main()

# Supplier quote comparison

A buyer comparing quotes for RFQ-HP-2026-114 gets one table and one flag list. Every price is shown as ex-GST rupees for one hose assembly, one bearing, or one pail. A line is comparable only when the spec matches and the commercial terms match. The tool does not award a supplier.

The five replies were transcribed by hand into `data/quotes.csv`. The app does not read emails, spreadsheets, or scans.

## How to run it

From this folder, with Python 3.12:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```


Open http://127.0.0.1:8000. The five transcribed replies load on their own. Stop the server with Ctrl+C.

To try another file, choose `data/test_data.csv` and click Upload. Restore the five replies puts the original file back. Download CSV saves the file that is currently loaded.

Tests:

```powershell
python -m unittest tests.test_compare -v
```

## Assumptions

- One row per supplier per item. A line that was not quoted has `quoted` set to `no` and the rate left blank. A blank rate stays blank. It is not stored as zero.
- `rate_basis` is `per_each`, `per_metre`, or `per_10`. A per-metre hose rate is multiplied by 2. A per-10 rate is divided by 10.
- `gst` is `exclusive` or `inclusive`. An inclusive rate is divided by 1.18. GST is not added again.
- `freight` is `included`, `estimated`, or `excluded`. An estimate is shown beside the line and is not a firm price. A note that says FOR destination is treated as freight included, and flagged for the buyer to confirm the destination.
- `payment` is `net_30_from_receipt`, `net_30`, or `advance_100`. "30 days" without "from receipt" is a check. The line can still be comparable. 100% advance is not comparable.
- `price_firm` is `yes` or `no`. Validity must be at least 30 days. Delivery must be within 21 days.
- Item 2 must be 22320 EK from SKF, FAG, NSK, or Timken. Item 3 must be lithium complex grease, NLGI 2. If the reply does not say complex, the line is not comparable until someone confirms it.
- Lowest is marked only among comparable lines for that item.
- The sentence under a flag comes from `source_note`. That note is the transcription, not the supplier's original sentence. The flag sentence itself is written in `app/normalize.py`.

## What breaks it

- An Excel workbook, a PDF, or an email. Save the sheet as CSV UTF-8. The file must end in `.csv`, be under 1 MB, and have at most 500 lines.
- A missing required column, a blank supplier, or a blank item. Extra columns are allowed.
- An extra comma in an empty cell. That shifts validity, delivery, and freight into the wrong fields. `data/quotes.csv` was written so the columns stay aligned.
- A wrong code. If Bharat's hose is stored as `per_each`, the price stays 1,950 and the per-metre flag never appears. The conversion follows the code in the CSV.
- A different RFQ. Changing the three lines on the page does not change the rules. A 4 metre hose, another bearing, or another grease grade would still be judged as this RFQ.
- The scan check looks for the text `3,99O` in the note. A different misread digit is not caught unless the stated amount does not match quantity times the rate.

## What I would do next

Keep these rules as the part that decides the price. The next step is a small spec file the rules read: hose length, approved makes, designation, NLGI grade, validity, and delivery. A model can draft the CSV from a new email, and a person checks that draft before it is compared. The model does not decide which line is comparable.

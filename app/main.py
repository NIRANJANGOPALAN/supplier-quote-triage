from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.intake import (
    REQUIRED_COLUMNS,
    SEED,
    active_path,
    line_summary,
    load_active,
    restore_seed,
    store_upload,
)
from app.normalize import evaluate, present

APP_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Supplier quote intake")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
templates.env.auto_reload = True


def render(request: Request, context: dict):
    return templates.TemplateResponse(request, "index.html", context)


@app.get("/")
def index(request: Request):
    error = request.query_params.get("error", "")
    notice = request.query_params.get("notice", "")
    columns: list[str] = []
    rows: list[dict[str, str]] = []
    label = ""
    try:
        columns, rows, label = load_active()
    except ValueError as exc:
        if not error:
            error = str(exc)
    summary = line_summary(rows)
    report = {"lines": [], "flags": [], "high_count": 0, "check_count": 0, "clear_count": 0}
    if rows:
        report = present(*evaluate(rows))
    return render(
        request,
        {
            "columns": columns,
            "rows": rows,
            "label": label,
            "error": error,
            "notice": notice,
            "summary": summary,
            "required_columns": REQUIRED_COLUMNS,
            "can_restore": active_path().name != SEED.name,
            "report": report,
        },
    )


@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    filename = file.filename or ""
    raw = await file.read()
    try:
        _columns, rows = store_upload(raw, filename)
    except ValueError as exc:
        return RedirectResponse(f"/?error={quote(str(exc))}", status_code=303)
    summary = line_summary(rows)
    line_word = "line" if summary["line_count"] == 1 else "lines"
    supplier_word = "supplier" if summary["supplier_count"] == 1 else "suppliers"
    notice = (
        f"Uploaded {summary['line_count']} {line_word} "
        f"from {summary['supplier_count']} {supplier_word}."
    )
    return RedirectResponse(f"/?notice={quote(notice)}", status_code=303)


@app.post("/restore")
def restore():
    restore_seed()
    return RedirectResponse(
        "/?notice=" + quote("Restored the five transcribed replies."),
        status_code=303,
    )


@app.get("/download")
def download():
    path = active_path()
    if not path.exists():
        return RedirectResponse("/?error=" + quote("No CSV to download."), status_code=303)
    return FileResponse(path, media_type="text/csv", filename="quotes.csv")

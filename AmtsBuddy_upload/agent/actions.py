"""Things the agent DOES after reading a letter: vault check, calendar file, PDF form filling."""
from datetime import date, datetime, timedelta

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject

from . import config
from .llm import VAULT_TYPES
from .storage import get_vault, now

# documents that go stale quickly even without an expiry date (days)
FRESHNESS_DAYS = {
    "enrolment_confirmation": 180,
    "study_success": 365,
    "financial_proof": 60,
    "income_proof": 90,
    "meldezettel": 365,
    "health_insurance": 365,
}


def parse_date(text):
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            pass
    return None


def days_left(deadline_text):
    d = parse_date(deadline_text)
    if d is None:
        return None
    return (d - now().date()).days


# ---------------------------------------------------------------- vault check
def vault_check(required_documents, deadline_text=""):
    """Compare the documents the letter asks for with what is stored in the vault."""
    vault = get_vault()
    deadline = parse_date(deadline_text) or now().date()
    items = []
    for req in required_documents or []:
        vtype = req.get("vault_type", "other")
        candidates = [d for d in vault if d["type"] == vtype]
        status, detail, doc = "missing", "Not in your vault yet.", None
        if vtype == "other" and not candidates:
            status, detail = "check", "Special document – check manually."
        for cand in sorted(candidates, key=lambda d: d["uploaded_at"], reverse=True):
            valid_until = parse_date(cand.get("valid_until", ""))
            uploaded = datetime.fromisoformat(cand["uploaded_at"]).date()
            if valid_until and valid_until < deadline:
                status, detail, doc = "expired", f"Your copy is only valid until {valid_until:%d.%m.%Y}.", cand
                continue
            max_age = FRESHNESS_DAYS.get(vtype)
            if max_age and (now().date() - uploaded).days > max_age:
                status, detail, doc = "outdated", f"Uploaded {uploaded:%d.%m.%Y} – probably too old, get a fresh one.", cand
                continue
            status, detail, doc = "ok", f"Found: {cand['title']}", cand
            break
        items.append({
            "name_de": req.get("name_de", ""),
            "name_translated": req.get("name_translated", ""),
            "vault_type": vtype,
            "vault_type_label": VAULT_TYPES.get(vtype, vtype),
            "note": req.get("note", ""),
            "status": status,
            "detail": detail,
            "doc_id": doc["id"] if doc else None,
            "filename": doc["filename"] if doc else None,
        })
    ready = sum(1 for i in items if i["status"] == "ok")
    return {"items": items, "ready": ready, "total": len(items)}


# ---------------------------------------------------------------- calendar (.ics)
def _ics_escape(text):
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def make_ics(case):
    """All-day calendar event on the deadline with alarms 7 days and 1 day before."""
    a = case["analysis"]
    d = parse_date(a.get("deadline", ""))
    if d is None:
        return None
    title = a.get("calendar_title") or f"Frist: {a.get('title', 'Behördenbrief')}"
    desc_lines = [a.get("summary", ""), "", "Next steps:"]
    for i, s in enumerate(a.get("next_steps", []) or [], 1):
        desc_lines.append(f"{i}. {s.get('step', '')}")
    if a.get("reference_number"):
        desc_lines.append(f"\nReference: {a['reference_number']}")
    office = a.get("office") or {}
    location = ", ".join(x for x in (office.get("name"), office.get("address")) if x)
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//AmtsBuddy//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:amtsbuddy-{case['id']}@amtsbuddy",
        f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{d:%Y%m%d}",
        f"DTEND;VALUE=DATE:{(d + timedelta(days=1)):%Y%m%d}",
        f"SUMMARY:{_ics_escape('⚠️ ' + title)}",
        f"DESCRIPTION:{_ics_escape(chr(10).join(desc_lines))}",
        f"LOCATION:{_ics_escape(location)}",
    ]
    for days in (7, 1):
        lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_ics_escape(title)}",
                  f"TRIGGER:-P{days}D", "END:VALARM"]
    lines += ["END:VEVENT", "END:VCALENDAR"]
    content = "\r\n".join(lines) + "\r\n"
    path = config.OUTPUT_DIR / f"case{case['number']}_deadline.ics"
    path.write_text(content, encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------- PDF forms
def read_form_fields(pdf_path):
    """Return {field_name: {type, options, current}} for a fillable PDF, or {} if it has no fields."""
    reader = PdfReader(pdf_path)
    raw = reader.get_fields() or {}
    fields = {}
    for name, f in list(raw.items())[:300]:
        ftype = {"/Tx": "text", "/Btn": "checkbox", "/Ch": "choice"}.get(f.get("/FT"), "other")
        info = {"type": ftype}
        if f.get("/_States_"):
            info["options"] = [str(s) for s in f["/_States_"]]
        if f.get("/Opt"):
            info["options"] = [str(o if not isinstance(o, list) else o[-1]) for o in f["/Opt"]]
        if f.get("/TU"):
            info["label"] = str(f["/TU"])
        fields[name] = info
    return fields


def fill_pdf_form(pdf_path, values, out_path):
    reader = PdfReader(pdf_path)
    writer = PdfWriter(clone_from=reader)
    raw = reader.get_fields() or {}
    clean = {}
    for name, value in values.items():
        if name not in raw or value in (None, ""):
            continue
        if raw[name].get("/FT") == "/Btn":
            value = str(value)
            if not value.startswith("/"):
                value = "/" + value
            clean[name] = NameObject(value) if value != "/Off" else NameObject("/Off")
        else:
            clean[name] = str(value)
    for page in writer.pages:
        try:
            writer.update_page_form_field_values(page, clean, auto_regenerate=False)
        except Exception:
            pass
    writer.set_need_appearances_writer(True)
    with open(out_path, "wb") as f:
        writer.write(f)
    return len(clean)

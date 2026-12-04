"""The agent loop for one letter: read -> understand -> check vault -> act -> notify."""
import re
import uuid

from . import actions, config, llm, telegram_client as tg
from .storage import get_profile, next_case_number, now, save_case

URGENCY_ICON = {"high": "🔴", "medium": "🟠", "low": "🟢"}
STATUS_ICON = {"ok": "✅", "missing": "❌", "expired": "⛔", "outdated": "⚠️", "check": "❔"}


def _safe_name(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:80] or "file"


def process_letter(files, text="", source_type="upload", source_detail="", force=True, language=None, log=print,
                   notify=True, owner="", notify_to=None):
    """
    files: list of (filename, bytes) – PDFs or photos of the letter (+ attached forms)
    text:  optional email body / pasted text
    force: if False (automatic Gmail check) non-official emails are skipped
    Returns the saved case dict, or None if skipped.
    """
    profile = get_profile()
    language = language or profile.get("language") or "English"
    case_id = uuid.uuid4().hex[:10]
    case_dir = config.LETTERS_DIR / case_id
    case_dir.mkdir(parents=True, exist_ok=True)

    saved_files, blocks = [], []
    for name, data in files:
        path = case_dir / _safe_name(name)
        path.write_bytes(data)
        saved_files.append(str(path))
        block = llm.file_to_content_block(data, name)
        if block:
            blocks.append(block)
    if text:
        blocks.append({"kind": "text", "text": "EMAIL / TEXT CONTENT:\n" + text[:30000]})
    if not blocks:
        raise ValueError("Nothing readable: upload a PDF, a photo or paste the text.")

    log(f"🧠 Reading the letter with AI ({llm.provider()})…")
    note = f"Source: {source_type} {source_detail}".strip()
    analysis = llm.analyze_letter(blocks, language, profile, now().date().isoformat(), note)

    if not force and not analysis.get("is_official_letter", True):
        log(f"↩️ Skipped – the AI says this is not an official letter that needs action ({analysis.get('authority') or 'unknown sender'}).")
        return None

    case = {
        "id": case_id, "number": next_case_number(),
        "created_at": now().isoformat(timespec="seconds"),
        "source": {"type": source_type, "detail": source_detail},
        "language": language, "files": saved_files, "analysis": analysis,
        "status": "open", "reminders_sent": [], "filled_forms": [], "ics_path": None,
        "draft_saved": False, "owner": owner,
    }

    log("🗂️ Checking your document vault…")
    case["vault_check"] = actions.vault_check(analysis.get("required_documents"), analysis.get("deadline", ""))

    log("📅 Creating calendar event…")
    case["ics_path"] = actions.make_ics(case)

    # Fill any fillable PDF form that came with the letter
    for path in saved_files:
        if path.lower().endswith(".pdf"):
            try:
                fields = actions.read_form_fields(path)
            except Exception:
                fields = {}
            if fields:
                log(f"📝 Filling form {path.split('/')[-1]}…")
                try:
                    fill_form_for_case(case, path, save=False)
                except Exception as e:
                    log(f"Form filling failed: {e}")

    save_case(case)
    if notify and tg.enabled() and (notify_to or tg.chat_id()):
        log("📲 Notifying you on Telegram…")
        try:
            notify_new_case(case, to=notify_to)
        except Exception as e:
            log(f"Telegram failed: {e}")
    log("✅ Done.")
    return case


def fill_form_for_case(case, form_path, save=True):
    fields = actions.read_form_fields(form_path)
    if not fields:
        raise ValueError("This PDF has no fillable fields.")
    values = llm.map_form_fields(fields, get_profile(), case)
    out = config.OUTPUT_DIR / f"case{case['number']}_filled_{_safe_name(form_path.split('/')[-1])}"
    n = actions.fill_pdf_form(form_path, values, out)
    entry = {"source": form_path, "path": str(out), "fields_filled": n, "fields_total": len(fields)}
    case.setdefault("filled_forms", []).append(entry)
    if save:
        save_case(case)
    return entry


# ------------------------------------------------------------------ Telegram texts
def case_summary_html(case):
    a = case["analysis"]
    e = tg.esc
    lines = [f"{URGENCY_ICON.get(a.get('urgency'), '⚪')} <b>#{case['number']} {e(a.get('title'))}</b>",
             f"🏛 {e(a.get('authority'))}"]
    if a.get("reference_number"):
        lines.append(f"🔖 {e(a['reference_number'])}")
    if a.get("deadline"):
        left = actions.days_left(a["deadline"])
        d = actions.parse_date(a["deadline"])
        when = f"{d:%d.%m.%Y}" if d else a["deadline"]
        left_txt = f" ({left} days left)" if left is not None and left >= 0 else " (OVERDUE)" if left is not None else ""
        lines.append(f"⏰ <b>Deadline: {when}</b>{left_txt}")
        if a.get("deadline_note"):
            lines.append(f"<i>{e(a['deadline_note'])}</i>")
    lines += ["", e(a.get("summary"))]
    if a.get("consequences_if_ignored"):
        lines.append(f"⚠️ {e(a['consequences_if_ignored'])}")
    pay = a.get("payment")
    if pay and pay.get("amount"):
        lines.append(f"💶 {e(pay.get('amount'))} {e(pay.get('currency', 'EUR'))} → {e(pay.get('recipient'))} "
                     f"IBAN {e(pay.get('iban'))} Ref: {e(pay.get('payment_reference'))}")
    vc = case.get("vault_check", {})
    if vc.get("items"):
        lines += ["", f"<b>Documents ({vc['ready']}/{vc['total']} ready):</b>"]
        for it in vc["items"]:
            lines.append(f"{STATUS_ICON.get(it['status'], '•')} {e(it['name_translated'] or it['name_de'])} – {e(it['detail'])}")
    steps = a.get("next_steps") or []
    if steps:
        lines += ["", "<b>Next steps:</b>"]
        for i, s in enumerate(steps, 1):
            lines.append(f"{i}. {e(s.get('step'))}")
    return "\n".join(lines)


def notify_new_case(case, to=None):
    """to=None: the owner's chat (bot with buttons, handled by worker.py).
    to=<chat id>: a chat linked on the website – no worker there, so files are sent directly instead of buttons."""
    if not tg.enabled():
        return
    if to is None:
        if not tg.chat_id():
            return
        buttons = [[("✅ Done", f"done:{case['id']}"), ("📝 Reply draft", f"draft:{case['id']}")],
                   [("📅 Calendar file", f"ics:{case['id']}")]]
        tg.send_message("📬 <b>New official letter</b>\n\n" + case_summary_html(case), buttons=buttons)
    else:
        tg.send_message("📬 <b>New official letter</b>\n\n" + case_summary_html(case), to=to)
        if case.get("ics_path"):
            tg.send_document(case["ics_path"], caption="📅 Tap to add the deadline to your calendar", to=to)
        if case["analysis"].get("reply_draft_de"):
            send_reply_draft(case, to=to)
    for form in case.get("filled_forms", []):
        tg.send_document(form["path"], caption=f"📝 Pre-filled form ({form['fields_filled']} fields) – please check before submitting", to=to)


def send_reply_draft(case, to=None):
    a = case["analysis"]
    if not a.get("reply_draft_de"):
        tg.send_message("No reply needed for this letter.", to=to)
        return
    text = (f"<b>Reply draft (German)</b>\nTo: {tg.esc(a.get('reply_to') or '—')}\n"
            f"Subject: {tg.esc(a.get('reply_subject_de'))}\n\n<pre>{tg.esc(a['reply_draft_de'])}</pre>")
    tg.send_message(text, to=to)


def deadlines_overview_html(cases):
    open_cases = sorted([c for c in cases if c.get("status") == "open"],
                        key=lambda c: c["analysis"].get("deadline") or "9999")
    if not open_cases:
        return "🎉 No open letters."
    lines = ["⏰ <b>Your open letters</b>"]
    for c in open_cases:
        a = c["analysis"]
        left = actions.days_left(a.get("deadline", ""))
        when = (f"{left} days left" if left is not None and left > 0 else "TODAY" if left == 0
                else "OVERDUE" if left is not None else "no deadline")
        missing = sum(1 for i in c.get("vault_check", {}).get("items", []) if i["status"] != "ok")
        extra = f" · {missing} document(s) missing" if missing else ""
        lines.append(f"{URGENCY_ICON.get(a.get('urgency'), '⚪')} #{c['number']} {tg.esc(a.get('title'))} – <b>{when}</b>{extra}")
    return "\n".join(lines)

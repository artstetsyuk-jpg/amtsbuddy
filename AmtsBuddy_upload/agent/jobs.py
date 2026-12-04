"""Background jobs: Gmail check, deadline reminders, Telegram bot handling."""
import time

from . import actions, config, gmail_client, llm, pipeline, telegram_client as tg
from .storage import get_case, get_cases, get_profile, get_state, save_case, save_state


# ------------------------------------------------------------------ Gmail
def check_gmail(log=print, address=None, password=None, language=None, notify=True, days=None, recheck=False,
                notify_to=None):
    """Look for new official letters in Gmail and process them. Returns number of new cases.
    address/password: a Gmail login typed in on the website (otherwise the .env one is used)."""
    own = (address or config.GMAIL_ADDRESS).strip().lower()
    key = "processed_message_ids" if own == config.GMAIL_ADDRESS.lower() else f"processed::{own}"
    state = get_state()
    processed = state.get(key, [])
    emails = gmail_client.fetch_candidate_emails(set() if recheck else set(processed), address=address,
                                                 password=password, days=days, log=log)
    if not emails:
        log("No new emails to look at (already checked ones are skipped).")
    new_cases = skipped = failed = irrelevant = 0
    failures_in_row = 0
    for i, mail in enumerate(emails):
        if not mail["relevant"]:
            irrelevant += 1
            if mail["message_id"] not in processed:
                processed.append(mail["message_id"])
            continue
        log(f"📧 ({i + 1}/{len(emails)}) {mail['subject']}")
        forced = mail["reason"] in ("tagged", "forwarded by you")
        text = f"From: {mail['from']}\nDate: {mail['date']}\nSubject: {mail['subject']}\n\n{mail['body']}"
        try:
            case = pipeline.process_letter(mail["attachments"], text=text, source_type="gmail",
                                           source_detail=mail["subject"], force=forced, log=log,
                                           language=language, notify=notify, owner=own, notify_to=notify_to)
            failures_in_row = 0
            if case:
                new_cases += 1
            else:
                skipped += 1
            # only remember emails that were really read (success or deliberately skipped)
            if mail["message_id"] not in processed:
                processed.append(mail["message_id"])
        except Exception as e:
            failed += 1
            failures_in_row += 1
            log(f"⚠️ Could not read this one (will retry next time): {str(e)[:200]}")
            if failures_in_row >= 3:
                log("⏸️ The AI is busy or the free limit is reached – stopping for now. Try again in a few minutes.")
                break
        time.sleep(4)  # stay under the free Gemini rate limit (~15 requests/minute)
    log(f"Summary: {new_cases} new letter(s) · {skipped} skipped (not an official letter that needs action) · "
        f"{failed} failed (will retry)")
    state = get_state()  # re-read: the Telegram part may have changed it meanwhile
    state[key] = processed[-3000:]
    save_state(state)
    return new_cases


# ------------------------------------------------------------------ reminders
def check_reminders(log=print):
    sent = 0
    for case in get_cases():
        if case.get("status") != "open":
            continue
        left = actions.days_left(case["analysis"].get("deadline", ""))
        if left is None:
            continue
        key = None
        if left < 0:
            key = "overdue"
        elif left in config.REMINDER_DAYS:
            key = f"d{left}"
        if not key or key in case.get("reminders_sent", []):
            continue
        a = case["analysis"]
        if key == "overdue":
            head = "🚨 <b>Deadline passed!</b>"
        elif left == 0:
            head = "⏰ <b>Deadline is TODAY</b>"
        else:
            head = f"⏰ <b>Reminder: {left} day{'s' if left != 1 else ''} left</b>"
        missing = [i for i in case.get("vault_check", {}).get("items", []) if i["status"] != "ok"]
        extra = ""
        if missing:
            extra = "\n\nStill missing:\n" + "\n".join(f"❌ {tg.esc(i['name_translated'] or i['name_de'])}" for i in missing)
        try:
            ok = tg.send_message(f"{head}\n#{case['number']} {tg.esc(a.get('title'))} – {tg.esc(a.get('authority'))}{extra}",
                                 buttons=[[("✅ Done", f"done:{case['id']}")]])
        except Exception as e:
            log(f"Reminder failed: {e}")
            ok = False
        if ok:
            case.setdefault("reminders_sent", []).append(key)
            save_case(case)
            sent += 1
    return sent


# ------------------------------------------------------------------ Telegram bot
HELP = ("I'm <b>AmtsBuddy</b> 🇦🇹📬\n\n"
        "• Send me a <b>photo or PDF</b> of an official letter (or forward one) and I'll explain it, "
        "check your documents, make a calendar event and draft a reply.\n"
        "• Paste the <b>text</b> of a letter (longer messages) and I'll analyze it.\n"
        "• Ask a short <b>question</b> and I'll answer about your latest open letter.\n\n"
        "/cases – open letters and deadlines\n/done 3 – mark letter #3 as done\n/help – this message")


def _open_cases():
    cases = [c for c in get_cases() if c.get("status") == "open"]
    return sorted(cases, key=lambda c: c["analysis"].get("deadline") or "9999")


def _handle_message(msg, log):
    chat = str(msg["chat"]["id"])
    state = get_state()
    allowed = config.TELEGRAM_CHAT_ID or state.get("telegram_chat_id")
    text = (msg.get("text") or msg.get("caption") or "").strip()

    if text.startswith("/start"):
        if not allowed:
            state["telegram_chat_id"] = chat
            save_state(state)
            allowed = chat
        if chat == str(allowed):
            tg.send_message("✅ Connected! Notifications will arrive in this chat.\n\n" + HELP, to=chat)
        else:
            tg.send_message("This bot is private.", to=chat)
        return
    if chat != str(allowed):
        tg.send_message("This bot is private.", to=chat)
        return

    language = get_profile().get("language") or "English"
    files = []
    if msg.get("photo"):
        name, data = tg.download_file(msg["photo"][-1]["file_id"])
        files.append((name if "." in name else "photo.jpg", data))
    if msg.get("document"):
        doc = msg["document"]
        name, data = tg.download_file(doc["file_id"])
        files.append((doc.get("file_name") or name, data))

    if files or len(text) > 250:
        tg.send_message("📥 Got it – reading the letter…", to=chat)
        try:
            pipeline.process_letter(files, text=text, source_type="telegram",
                                    source_detail=text[:60], force=True, log=log)
        except Exception as e:
            tg.send_message(f"Sorry, that failed: {tg.esc(e)}", to=chat)
        return

    if text.startswith("/help"):
        tg.send_message(HELP, to=chat)
    elif text.startswith("/cases"):
        cases = _open_cases()
        if not cases:
            tg.send_message("🎉 No open letters.", to=chat)
            return
        lines = ["<b>Open letters:</b>"]
        for c in cases:
            a = c["analysis"]
            left = actions.days_left(a.get("deadline", ""))
            when = f"{left} days" if left is not None and left >= 0 else ("OVERDUE" if left is not None else "no deadline")
            lines.append(f"{pipeline.URGENCY_ICON.get(a.get('urgency'), '⚪')} #{c['number']} {tg.esc(a.get('title'))} – {when}")
        tg.send_message("\n".join(lines), to=chat)
    elif text.startswith("/done"):
        parts = text.split()
        for c in get_cases():
            if len(parts) > 1 and str(c["number"]) == parts[1].lstrip("#"):
                c["status"] = "done"
                save_case(c)
                tg.send_message(f"✅ #{c['number']} marked as done.", to=chat)
                return
        tg.send_message("Usage: /done 3", to=chat)
    elif text:
        cases = _open_cases()
        if not cases:
            tg.send_message("No open letter to ask about. Send me a photo or PDF of one!", to=chat)
            return
        latest = sorted(cases, key=lambda c: c["created_at"])[-1]
        try:
            tg.send_message(tg.esc(llm.answer_question(latest, text, language)), to=chat)
        except Exception as e:
            tg.send_message(f"Sorry, that failed: {tg.esc(e)}", to=chat)


def _handle_callback(cb):
    tg.answer_callback(cb["id"])
    action, _, case_id = (cb.get("data") or "").partition(":")
    case = get_case(case_id)
    if not case:
        tg.send_message("Letter not found (maybe deleted).")
        return
    if action == "done":
        case["status"] = "done"
        save_case(case)
        tg.send_message(f"✅ #{case['number']} marked as done. No more reminders.")
    elif action == "draft":
        pipeline.send_reply_draft(case)
    elif action == "ics":
        if case.get("ics_path"):
            tg.send_document(case["ics_path"], caption="Open this file to add the deadline to your calendar.")
        else:
            tg.send_message("This letter has no deadline.")


def poll_telegram(log=print, timeout=25):
    state = get_state()
    updates = tg.get_updates(state.get("telegram_offset", 0), timeout=timeout)
    for upd in updates:
        state = get_state()
        state["telegram_offset"] = upd["update_id"] + 1
        save_state(state)
        try:
            if "message" in upd:
                _handle_message(upd["message"], log)
            elif "callback_query" in upd:
                _handle_callback(upd["callback_query"])
        except Exception as e:
            log(f"Telegram update failed: {e}")
    return len(updates)

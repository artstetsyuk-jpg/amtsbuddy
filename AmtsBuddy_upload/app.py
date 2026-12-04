"""AmtsBuddy – website. Start with:  streamlit run app.py"""
from pathlib import Path

import streamlit as st

from agent import actions, config, gmail_client, jobs, llm, pipeline, telegram_client as tg
from agent.storage import (add_vault_doc, delete_case, delete_vault_doc, get_case, get_cases,
                           get_profile, get_vault, now, save_case, save_profile, set_owner)

st.set_page_config(page_title="AmtsBuddy", page_icon="📬", layout="wide")

st.markdown("""
<style>
.block-container {padding-top: 2rem; max-width: 1150px;}
.ab-card {border: 1px solid rgba(128,128,128,.25); border-radius: 14px; padding: 1rem 1.2rem; margin-bottom: .8rem;}
.ab-badge {display:inline-block; padding: .15rem .6rem; border-radius: 999px; font-size: .8rem; font-weight: 600; margin-right:.4rem;}
.ab-high {background:#fde2e1; color:#a1261b;} .ab-medium {background:#fff1d6; color:#8a5a00;}
.ab-low {background:#dff5e3; color:#1d6b33;} .ab-done {background:#e6e6e6; color:#555;}
.ab-big {font-size: 1.6rem; font-weight: 700;}
</style>
""", unsafe_allow_html=True)

URG_LABEL = {"high": "Urgent", "medium": "Soon", "low": "Relaxed"}
SAMPLES_DIR = config.BASE_DIR / "samples"


def gmail_login():
    """Gmail login typed in on this page (this browser tab only), else the one from .env, else None."""
    if st.session_state.get("gmail_addr") and st.session_state.get("gmail_pw"):
        return st.session_state["gmail_addr"], st.session_state["gmail_pw"]
    if config.GMAIL_ADDRESS and config.GMAIL_APP_PASSWORD:
        return config.GMAIL_ADDRESS, config.GMAIL_APP_PASSWORD
    return None


def gmail_is_own_session():
    return bool(st.session_state.get("gmail_addr"))


def tg_session_chat():
    """Telegram chat linked on the website in this browser tab (online version)."""
    return st.session_state.get("tg_chat")


def tg_ok():
    """Can we send Telegram messages for this visitor?"""
    if not tg.enabled():
        return False
    if tg_session_chat():
        return True
    return bool(tg.chat_id()) and not config.APP_PASSWORD  # owner's chat only on the private laptop version


def owner_key():
    """Who owns letters created in this browser tab: the connected Gmail, else a random visitor id."""
    if gmail_is_own_session():
        return st.session_state["gmail_addr"].lower()
    if config.APP_PASSWORD:
        import secrets as _s
        return st.session_state.setdefault("visitor_id", "visitor-" + _s.token_hex(6))
    return ""


def my_cases(cases):
    """Online (password set): everyone only sees their own letters. Laptop: everything."""
    if config.APP_PASSWORD or gmail_is_own_session():
        me = owner_key()
        return [c for c in cases if c.get("owner") == me]
    return cases

# ---------------------------------------------------------------- password gate
if config.APP_PASSWORD and not st.session_state.get("logged_in"):
    st.title("📬 AmtsBuddy")
    st.caption("Your agent for official letters in Austria.")
    with st.form("login"):
        pw = st.text_input("Password", type="password")
        if st.form_submit_button("Enter", type="primary"):
            if pw == config.APP_PASSWORD:
                st.session_state["logged_in"] = True
                st.rerun()
            else:
                st.error("Wrong password.")
    st.stop()

# Every visitor gets their own profile, vault and letters (online). On the laptop owner_key() is "".
set_owner(owner_key())


def deadline_text(a):
    d = actions.parse_date(a.get("deadline", ""))
    if not d:
        return "No deadline"
    left = (d - now().date()).days
    if left < 0:
        return f"{d:%d.%m.%Y} · overdue by {-left} days"
    if left == 0:
        return f"{d:%d.%m.%Y} · TODAY"
    return f"{d:%d.%m.%Y} · {left} days left"


def badge(case):
    if case.get("status") == "done":
        return '<span class="ab-badge ab-done">Done</span>'
    u = case["analysis"].get("urgency", "low")
    return f'<span class="ab-badge ab-{u}">{URG_LABEL.get(u, u)}</span>'


# ======================================================================= case view
def render_case(case, expanded_tools=True):
    a = case["analysis"]
    cid = case["id"]
    st.markdown(f"### #{case['number']} · {a.get('title', 'Letter')}")
    st.markdown(f"{badge(case)} **{a.get('authority', '')}**"
                + (f" · Ref. `{a['reference_number']}`" if a.get("reference_number") else "")
                + f" · via {case['source']['type']}", unsafe_allow_html=True)

    c1, c2, c3 = st.columns(3)
    c1.metric("Deadline", deadline_text(a).split(" · ")[0])
    if a.get("deadline"):
        c1.caption("⏳ " + deadline_text(a).split(" · ")[-1])
    vc = case.get("vault_check", {})
    c2.metric("Documents ready", f"{vc.get('ready', 0)}/{vc.get('total', 0)}")
    pay = a.get("payment") or {}
    c3.metric("To pay", f"{pay.get('amount')} {pay.get('currency', 'EUR')}" if pay.get("amount") else "—")

    if a.get("confidence") == "low":
        st.warning("The agent is not very sure about this letter (bad photo or unclear text). Double-check the details.")

    st.markdown("#### 💬 What this means")
    st.write(a.get("summary", ""))
    if a.get("deadline_note"):
        st.caption("⏰ " + a["deadline_note"])
    if a.get("consequences_if_ignored"):
        st.error("If you ignore it: " + a["consequences_if_ignored"])
    if pay.get("amount"):
        st.info(f"💶 **{pay.get('amount')} {pay.get('currency', 'EUR')}** to {pay.get('recipient', '')}  \n"
                f"IBAN: `{pay.get('iban', '')}`  BIC: `{pay.get('bic', '')}`  \nReference: `{pay.get('payment_reference', '')}`")

    left, right = st.columns([1.1, 1])
    with left:
        st.markdown("#### ✅ Next steps")
        for i, s in enumerate(a.get("next_steps") or [], 1):
            st.markdown(f"**{i}. {s.get('step', '')}**  \n{s.get('details', '')}")
        office = a.get("office") or {}
        if any(office.values()):
            st.markdown("#### 🏛 Office")
            for k, label in (("name", ""), ("address", "📍 "), ("opening_hours", "🕘 "), ("phone", "📞 "),
                             ("email", "✉️ "), ("website", "🌐 ")):
                if office.get(k):
                    st.markdown(f"{label}{office[k]}")
            if office.get("address"):
                q = office["address"].replace(" ", "+")
                st.markdown(f"[Route with Google Maps](https://www.google.com/maps/dir/?api=1&destination={q}&travelmode=transit)")
        if (a.get("form") or {}).get("name"):
            f = a["form"]
            st.markdown(f"#### 📄 Form needed\n{f['name']}" + (f" – [open]({f['url']})" if f.get("url") else ""))

    with right:
        st.markdown("#### 🗂️ Your documents")
        if not vc.get("items"):
            st.caption("The letter doesn't ask for documents.")
        for it in vc.get("items", []):
            icon = pipeline.STATUS_ICON.get(it["status"], "•")
            st.markdown(f"{icon} **{it['name_translated'] or it['name_de']}**  \n"
                        f"<span style='opacity:.7'>{it['name_de']} · {it['detail']}</span>", unsafe_allow_html=True)
            if it.get("note"):
                st.caption(it["note"])
        if any(i["status"] != "ok" for i in vc.get("items", [])):
            if st.button("🔄 Re-check after uploading to vault", key=f"recheck_{cid}"):
                case["vault_check"] = actions.vault_check(a.get("required_documents"), a.get("deadline", ""))
                save_case(case)
                st.rerun()

    if not expanded_tools:
        return

    st.markdown("---")
    t1, t2, t3, t4 = st.tabs(["✉️ Reply draft", "📝 Fill a form", "❓ Ask", "⚙️ Case"])

    with t1:
        if not a.get("reply_draft_de"):
            st.caption("The agent thinks no written reply is needed.")
        to = st.text_input("To", a.get("reply_to", ""), key=f"to_{cid}")
        subj = st.text_input("Subject", a.get("reply_subject_de", ""), key=f"subj_{cid}")
        body = st.text_area("Text (German)", a.get("reply_draft_de", ""), height=260, key=f"body_{cid}")
        b1, b2, b3 = st.columns(3)
        if b1.button("💾 Save to Gmail drafts", key=f"gd_{cid}", disabled=gmail_login() is None):
            try:
                addr, pw = gmail_login()
                folder = gmail_client.create_draft(to, subj, body, address=addr, password=pw)
                case["draft_saved"] = True
                a["reply_to"], a["reply_subject_de"], a["reply_draft_de"] = to, subj, body
                save_case(case)
                st.success(f"Saved in Gmail ({folder}). Review it and press Send yourself.")
            except Exception as e:
                st.error(f"Gmail failed: {e}")
        if b2.button("📲 Send to Telegram", key=f"tgd_{cid}", disabled=not tg_ok()):
            a["reply_to"], a["reply_subject_de"], a["reply_draft_de"] = to, subj, body
            save_case(case)
            try:
                pipeline.send_reply_draft(case, to=tg_session_chat())
                st.success("Sent to your Telegram.")
            except Exception as e:
                st.error(str(e))
        b3.download_button("⬇️ Download .txt", f"An: {to}\nBetreff: {subj}\n\n{body}",
                           file_name=f"antwort_{case['number']}.txt", key=f"dl_{cid}")

    with t2:
        for fi, form in enumerate(case.get("filled_forms", [])):
            p = Path(form["path"])
            if p.exists():
                st.download_button(f"⬇️ {p.name} ({form['fields_filled']}/{form['fields_total']} fields filled)",
                                   p.read_bytes(), file_name=p.name, key=f"ff_{cid}_{fi}_{p.name}")
        st.caption("Upload the official (fillable) PDF form – the agent fills it with your vault profile. "
                   "Always check it before you submit!")
        blank = st.file_uploader("Fillable PDF form", type=["pdf"], key=f"form_{cid}")
        if blank and st.button("📝 Fill it", key=f"fill_{cid}"):
            path = Path(case["files"][0]).parent / ("form_" + blank.name.replace(" ", "_"))
            path.write_bytes(blank.getvalue())
            with st.spinner("Filling…"):
                try:
                    entry = pipeline.fill_form_for_case(case, str(path))
                    st.success(f"Filled {entry['fields_filled']} of {entry['fields_total']} fields.")
                    st.rerun()
                except Exception as e:
                    st.error(str(e))

    with t3:
        q = st.text_input("Question about this letter", key=f"q_{cid}",
                          placeholder="e.g. Can I send the documents by email instead?")
        if q and st.button("Ask", key=f"ask_{cid}"):
            with st.spinner("Thinking…"):
                try:
                    st.write(llm.answer_question(case, q, case.get("language", "English")))
                except Exception as e:
                    st.error(str(e))

    with t4:
        b1, b2, b3, b4 = st.columns(4)
        if case.get("ics_path") and Path(case["ics_path"]).exists():
            b1.download_button("📅 Calendar (.ics)", Path(case["ics_path"]).read_bytes(),
                               file_name=Path(case["ics_path"]).name, mime="text/calendar", key=f"ics_{cid}")
        if b2.button("📲 Send summary to Telegram", key=f"tgs_{cid}", disabled=not tg_ok()):
            try:
                pipeline.notify_new_case(case, to=tg_session_chat())
                st.success("Sent.")
            except Exception as e:
                st.error(str(e))
        if case.get("status") == "open":
            if b3.button("✅ Mark done", key=f"done_{cid}"):
                case["status"] = "done"
                save_case(case)
                st.rerun()
        else:
            if b3.button("↩️ Reopen", key=f"reopen_{cid}"):
                case["status"] = "open"
                save_case(case)
                st.rerun()
        if b4.button("🗑 Delete", key=f"del_{cid}"):
            delete_case(cid)
            st.session_state.pop("last_case", None)
            st.rerun()
        st.caption("Original files:")
        for fi, f in enumerate(case.get("files", [])):
            p = Path(f)
            if p.exists():
                st.download_button(p.name, p.read_bytes(), file_name=p.name, key=f"orig_{cid}_{fi}")


# ======================================================================= pages
def page_inbox():
    st.title("📬 AmtsBuddy")
    st.caption("Your agent for official letters in Austria – MA 35, Finanzamt, ÖGK, Meldeamt, uni, fines, landlords…")
    cases = my_cases(get_cases())
    open_cases = [c for c in cases if c.get("status") == "open"]
    week = [c for c in open_cases if (actions.days_left(c["analysis"].get("deadline", "")) or 999) <= 7]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Open letters", len(open_cases))
    m2.metric("Due within 7 days", len(week))
    m3.metric("Urgent", sum(1 for c in open_cases if c["analysis"].get("urgency") == "high"))
    m4.metric("Done", len(cases) - len(open_cases))

    c1, c2 = st.columns([1, 3])
    with c2.popover("⚙️ Gmail check options"):
        days = st.select_slider("Look back", options=[7, 14, 30, 60, 90, 180], value=30,
                                format_func=lambda d: f"{d} days")
        recheck = st.checkbox("Also re-check emails that were already looked at",
                              help="Use this if a letter was skipped before. May create duplicates.")
    if c1.button("📧 Check Gmail now", disabled=gmail_login() is None, use_container_width=True):
        with st.status("Checking Gmail…", expanded=True) as status:
            try:
                addr, pw = gmail_login()
                n = jobs.check_gmail(log=st.write, address=addr, password=pw, days=days, recheck=recheck,
                                     language=get_profile().get("language"), notify=tg_ok(),
                                     notify_to=tg_session_chat())
                status.update(label=f"Gmail checked – {n} new letter(s)", state="complete")
            except Exception as e:
                status.update(label=f"Gmail failed: {e}", state="error")
    if tg_ok():
        if c1.button("📲 Send my deadlines to Telegram", use_container_width=True):
            try:
                tg.send_message(pipeline.deadlines_overview_html(my_cases(get_cases())), to=tg_session_chat())
                st.toast("Sent to Telegram ✅")
            except Exception as e:
                st.error(str(e))
    if gmail_login() is None:
        c2.caption("Gmail is not connected yet – connect it under ⚙️ Settings.")
    else:
        c2.caption(f"Gmail: {gmail_login()[0]}")

    t1, t2 = st.columns(2)
    show_done = t1.toggle("Show done letters", value=False)
    shown = cases if show_done else open_cases
    shown = sorted(shown, key=lambda c: (c.get("status") != "open", c["analysis"].get("deadline") or "9999"))
    if not shown:
        st.info("No letters yet. Go to **➕ New letter**, send a photo to your Telegram bot, "
                "or forward an email to yourself with **#amt** in the subject.")
    for case in shown:
        a = case["analysis"]
        label = f"#{case['number']} · {a.get('title', '')} — {a.get('authority', '')} — {deadline_text(a)}"
        icon = {"high": "🔴", "medium": "🟠", "low": "🟢"}.get(a.get("urgency"), "⚪") if case.get("status") == "open" else "✔️"
        with st.expander(f"{icon} {label}"):
            render_case(case)


def page_new():
    st.title("➕ New letter")
    st.caption("Upload a photo or PDF of the letter (several pages = several files), or paste an email. "
               "If an official PDF form is attached, the agent fills it too.")
    profile = get_profile()
    lang = st.selectbox("Explain it to me in", config.LANGUAGES,
                        index=config.LANGUAGES.index(profile["language"]) if profile["language"] in config.LANGUAGES else 0)

    def run(file_list, text=""):
        ok, msg = llm.ready()
        if not ok:
            st.error(msg + " – see Settings.")
            return
        with st.status("Agent working…", expanded=True) as status:
            try:
                case = pipeline.process_letter(file_list, text=text, source_type="upload", source_detail="website",
                                               force=True, language=lang, log=st.write,
                                               notify=tg_ok(), notify_to=tg_session_chat(),
                                               owner=owner_key())
                st.session_state["last_case"] = case["id"]
                status.update(label="Done!", state="complete", expanded=False)
            except Exception as e:
                status.update(label=f"Failed: {e}", state="error")

    samples = {
        "MA 35 – missing documents for residence permit (+ form to fill)":
            ["sample_MA35_Nachreichung.pdf", "sample_form_Verlaengerungsantrag.pdf"],
        "Police – parking fine (payment + objection deadline)": ["sample_Strafverfuegung_Parken.pdf"],
    }
    with st.container(border=True):
        st.markdown("**🧪 No letter at hand? Try a fictional sample**")
        c1, c2 = st.columns([3, 1])
        choice = c1.selectbox("Sample", list(samples), label_visibility="collapsed")
        if c2.button("▶️ Try sample", use_container_width=True):
            run([(n, (SAMPLES_DIR / n).read_bytes()) for n in samples[choice] if (SAMPLES_DIR / n).exists()])

    files = st.file_uploader("Letter files", type=["pdf", "png", "jpg", "jpeg", "webp"], accept_multiple_files=True)
    text = st.text_area("…or paste the text / email", height=150)
    if st.button("🚀 Let the agent handle it", type="primary", disabled=not (files or text.strip())):
        run([(f.name, f.getvalue()) for f in files or []], text.strip())
    if st.session_state.get("last_case"):
        case = get_case(st.session_state["last_case"])
        if case:
            st.markdown("---")
            render_case(case)


def page_vault():
    st.title("🗂️ My vault")
    st.caption("Saved once, used for every letter: to check which documents you already have and to fill forms. "
               + ("Only you see your vault (linked to your Gmail, or to this browser tab if Gmail isn't connected). "
                  "The free hosting forgets everything when the app restarts – use fake data."
                  if config.APP_PASSWORD else "Stored only on this computer in the data/ folder."))
    profile = get_profile()
    with st.form("profile"):
        st.subheader("Personal data")
        cols = st.columns(3)
        fields = [
            ("first_name", "First name"), ("last_name", "Last name"), ("date_of_birth", "Date of birth (DD.MM.YYYY)"),
            ("place_of_birth", "Place of birth"), ("nationality", "Nationality"), ("sex", "Sex"),
            ("passport_number", "Passport number"), ("passport_valid_until", "Passport valid until"),
            ("residence_permit_type", "Residence permit type"), ("residence_permit_valid_until", "Permit valid until"),
            ("address_street", "Street + number"), ("address_zip", "Postcode"), ("address_city", "City"),
            ("address_country", "Country"), ("email", "Email"), ("phone", "Phone"),
            ("university", "University"), ("student_id", "Student ID (Matrikelnr.)"),
            ("study_programme", "Study programme"), ("social_security_number", "Social security no. (SV-Nr.)"),
            ("tax_number", "Tax number"),
        ]
        new = dict(profile)
        for i, (key, label) in enumerate(fields):
            new[key] = cols[i % 3].text_input(label, profile.get(key, ""))
        new["language"] = st.selectbox("Default explanation language", config.LANGUAGES,
                                       index=config.LANGUAGES.index(profile["language"]) if profile["language"] in config.LANGUAGES else 0)
        if st.form_submit_button("💾 Save profile", type="primary"):
            save_profile(new)
            st.success("Saved.")

    st.subheader("Documents")
    with st.form("upload_doc", clear_on_submit=True):
        c1, c2, c3 = st.columns([1.3, 1.3, 1])
        dtype = c1.selectbox("Type", list(llm.VAULT_TYPES), format_func=lambda k: llm.VAULT_TYPES[k])
        title = c2.text_input("Title", placeholder="e.g. Studienbestätigung WS 2026")
        valid = c3.text_input("Valid until (optional)", placeholder="DD.MM.YYYY")
        f = st.file_uploader("File", type=["pdf", "png", "jpg", "jpeg"])
        if st.form_submit_button("➕ Add to vault"):
            if not f:
                st.error("Choose a file.")
            else:
                path = config.VAULT_DIR / f"{now():%Y%m%d%H%M%S}_{f.name.replace(' ', '_')}"
                path.write_bytes(f.getvalue())
                d = actions.parse_date(valid)
                add_vault_doc(dtype, title or llm.VAULT_TYPES[dtype], str(path), d.isoformat() if d else "")
                st.success("Added.")
    vault = get_vault()
    if not vault:
        st.info("Vault is empty. Add your passport, Meldezettel, enrolment confirmation, insurance proof…")
    for d in sorted(vault, key=lambda x: x["type"]):
        c1, c2, c3, c4 = st.columns([2.5, 2, 1.2, .6])
        c1.markdown(f"**{d['title']}**  \n<span style='opacity:.7'>{llm.VAULT_TYPES.get(d['type'], d['type'])}</span>",
                    unsafe_allow_html=True)
        c2.caption(f"Added {d['uploaded_at'][:10]}" + (f" · valid until {d['valid_until']}" if d.get("valid_until") else ""))
        p = Path(d["filename"])
        if p.exists():
            c3.download_button("Open", p.read_bytes(), file_name=p.name, key=f"v_{d['id']}")
        if c4.button("🗑", key=f"vd_{d['id']}"):
            delete_vault_doc(d["id"])
            st.rerun()


def page_settings():
    st.title("⚙️ Settings & connections")
    st.caption("Secrets live in the .env file next to app.py. After changing it, restart the website and the worker.")

    def row(name, ok, hint):
        st.markdown(f"{'✅' if ok else '❌'} **{name}** — {hint}")

    ai_ok, ai_msg = llm.ready()
    row(f"AI ({llm.provider()})", ai_ok, ai_msg)
    login = gmail_login()
    row("Gmail", login is not None,
        (login[0] + (" (connected in this browser tab)" if gmail_is_own_session() else " (from .env)"))
        if login else "not connected – use the box below")
    row("Telegram bot", tg.enabled(), "token set" if tg.enabled() else "set TELEGRAM_BOT_TOKEN")
    if config.APP_PASSWORD:
        row("Telegram chat", bool(tg_session_chat()),
            "connected in this browser tab" if tg_session_chat() else "not connected – use the box below")
    else:
        row("Telegram chat", bool(tg.chat_id()),
            f"chat {tg.chat_id()}" if tg.chat_id() else "start `python worker.py`, then send /start to your bot")

    if st.button("🧠 Test AI connection", disabled=not ai_ok):
        with st.spinner("Asking the AI…"):
            try:
                st.success("AI answered: " + llm.complete("", [{"kind": "text", "text": "Reply with exactly: AmtsBuddy ready"}], max_tokens=50))
            except Exception as e:
                st.error(str(e))

    c1, c2, c3 = st.columns(3)
    if c1.button("📲 Send test message", disabled=not tg_ok()):
        try:
            tg.send_message("👋 Test from AmtsBuddy – notifications work!", to=tg_session_chat())
            st.success("Sent.")
        except Exception as e:
            st.error(str(e))
    if c2.button("⏰ Send due reminders now", disabled=not (tg.enabled() and tg.chat_id()) or bool(config.APP_PASSWORD)):
        st.write(f"{jobs.check_reminders(log=st.write)} reminder(s) sent.")
    if c3.button("📧 Test Gmail login", disabled=login is None):
        try:
            gmail_client.test_login(*login)
            st.success(f"Gmail works ({login[0]}).")
        except Exception as e:
            st.error(f"Gmail failed: {e}")

    if config.APP_PASSWORD and tg.enabled():
        st.markdown("#### 📲 Connect your Telegram")
        if tg_session_chat():
            st.success("Telegram connected – new letters, calendar files and reply drafts are sent to your chat "
                       "(only while this browser tab is open; nothing is saved).")
            if st.button("Disconnect Telegram"):
                st.session_state.pop("tg_chat", None)
                st.rerun()
        else:
            import secrets as _secrets
            code = st.session_state.setdefault("tg_code", _secrets.token_hex(4))
            try:
                link = f"https://t.me/{tg.bot_username()}?start={code}"
                st.markdown(f"1. **[Open the AmtsBuddy bot in Telegram]({link})** and press **Start**  \n"
                            "2. Come back here and click the button below.")
                if st.button("✅ I pressed Start"):
                    chat, name = tg.find_start_code(code)
                    if chat:
                        st.session_state["tg_chat"] = chat
                        tg.send_message(f"✅ Connected{(', ' + tg.esc(name)) if name else ''}! "
                                        "AmtsBuddy will send your letters here.", to=chat)
                        st.rerun()
                    else:
                        st.warning("Didn't see your Start yet – open the link, press Start, wait 5 seconds and try again.")
            except Exception as e:
                st.error(f"Telegram problem: {e}")
            st.caption("Note: the online version can't send automatic reminders while nobody has the site open – "
                       "use “📲 Send my deadlines to Telegram” in the Inbox.")

    st.markdown("#### 📧 Connect your Gmail")
    if gmail_is_own_session():
        st.success(f"Connected as **{st.session_state['gmail_addr']}** – only in this browser tab. "
                   "Nothing is saved; closing the tab disconnects.")
        if st.button("Disconnect Gmail"):
            st.session_state.pop("gmail_addr", None)
            st.session_state.pop("gmail_pw", None)
            st.rerun()
    else:
        st.caption("The agent reads only official-looking emails (from *.gv.at, universities, ÖGK, ORF-Beitrag…, "
                   "or with words like *Frist*, *Mahnung*) – or any email you tag with **#amt** in the subject. "
                   "It never sends anything; replies go to your drafts.")
        with st.expander("How do I get an App Password? (2 minutes)"):
            st.markdown("1. Turn on **2-Step Verification**: myaccount.google.com → Security\n"
                        "2. Open **myaccount.google.com/apppasswords**\n"
                        "3. Name it `AmtsBuddy` → **Create** → copy the 16-letter code\n"
                        "4. You can delete it there any time to cut access.")
        with st.form("gmail_connect"):
            g1, g2 = st.columns(2)
            addr = g1.text_input("Gmail address", placeholder="name@gmail.com")
            pw = g2.text_input("App Password (16 letters)", type="password")
            if st.form_submit_button("Connect", type="primary"):
                try:
                    gmail_client.test_login(addr.strip(), pw)
                    st.session_state["gmail_addr"] = addr.strip()
                    st.session_state["gmail_pw"] = pw.replace(" ", "")
                    st.rerun()
                except Exception as e:
                    st.error(str(e))
        st.caption("⚠️ With the free Gemini AI, Google may use the analysed emails to improve its models.")

    st.markdown("""
#### How the agent works
- **Website** (`streamlit run app.py`): upload letters, see cases, edit reply drafts, manage your vault.
- **Worker** (`python worker.py`, keep it running): checks Gmail every few minutes, runs your Telegram bot,
  sends reminders **7, 3 and 1 days before** and on the deadline day.
- **Gmail:** official senders (*.gv.at, ÖGK, universities, ORF-Beitrag…) and letter keywords are picked up
  automatically. To force any email, **forward it to yourself** or put **#amt** in the subject.
- **Telegram:** send a photo/PDF of a paper letter, paste text, or ask a question about your latest letter.
- Nothing is ever sent to an authority automatically – replies go to your Gmail drafts for you to check.
""")


PAGES = {"📬 Inbox": page_inbox, "➕ New letter": page_new, "🗂️ My vault": page_vault, "⚙️ Settings": page_settings}
with st.sidebar:
    st.markdown("## 📬 AmtsBuddy")
    page = st.radio("Navigate", list(PAGES), label_visibility="collapsed")
    st.markdown("---")
    open_n = sum(1 for c in my_cases(get_cases()) if c.get("status") == "open")
    st.caption(f"{open_n} open letter(s)")
    st.caption("Not legal advice – for court or legal matters ask ÖH Beratung or Arbeiterkammer.")
    if config.APP_PASSWORD:
        st.warning("Test version – please use fake data and the sample letters, not your real documents.")
PAGES[page]()

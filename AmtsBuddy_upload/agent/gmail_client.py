"""Gmail via IMAP with an app password (no Google Cloud project needed).

- fetch_candidate_emails(): new emails that look official, or that you forwarded/tagged with #amt
- create_draft(): puts the German reply into your Gmail "Drafts" folder (nothing is sent automatically)
"""
import email
import imaplib
import re
import time
from datetime import timedelta
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parseaddr

from . import config
from .storage import now

OFFICIAL_DOMAINS = [
    "gv.at", "oegk.at", "sozialversicherung.at", "svs.at", "bva.at", "orf-beitrag.at", "gis.at",
    "ams.at", "univie.ac.at", "tuwien.ac.at", "wu.ac.at", "meduniwien.ac.at", "boku.ac.at",
    "oeh.ac.at", "wienenergie.at", "wienerwohnen.at", "post.at", "brz.gv.at", "usp.gv.at",
    "oesterreich.gv.at", "stuwo.at", "oead.at", "finanzonline.bmf.gv.at",
]
KEYWORDS = [
    "bescheid", "frist", "aufforderung", "mahnung", "zahlungserinnerung", "strafverfügung",
    "strafverfuegung", "vorladung", "nachreichung", "nachzureichen", "aufenthaltstitel",
    "meldebestätigung", "studienbeitrag", "beitragsvorschreibung", "vorschreibung", "zustellung",
    "rsa-brief", "rsb-brief", "steuer", "finanzamt", "ma 35", "ma35", "magistrat", "behörde",
    "einspruch", "beschwerde", "säumnis", "exmatrikulation", "kündigung", "deadline", "residence permit",
]


def _decode(value):
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _creds(address=None, password=None):
    """Use the given login (e.g. typed in on the website) or fall back to the .env values."""
    address = (address or config.GMAIL_ADDRESS).strip()
    password = (password or config.GMAIL_APP_PASSWORD).replace(" ", "")
    if not (address and password):
        raise RuntimeError("No Gmail connected – set it in .env or connect it under Settings.")
    return address, password


def _connect(address=None, password=None):
    address, password = _creds(address, password)
    imap = imaplib.IMAP4_SSL("imap.gmail.com", 993)
    try:
        imap.login(address, password)
    except imaplib.IMAP4.error:
        raise RuntimeError("Gmail login failed. Check the address and use a Google *App Password* "
                           "(myaccount.google.com/apppasswords), not your normal password.")
    return imap


def test_login(address=None, password=None):
    imap = _connect(address, password)
    imap.logout()
    return True


def _body_text(msg):
    plain, html = [], []
    for part in msg.walk():
        if part.get_content_maintype() == "multipart" or part.get_filename():
            continue
        ctype = part.get_content_type()
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="ignore")
        except Exception:
            continue
        if ctype == "text/plain":
            plain.append(text)
        elif ctype == "text/html":
            html.append(re.sub(r"<[^>]+>", " ", text))
    text = "\n".join(plain) if plain else "\n".join(html)
    return re.sub(r"[ \t]+", " ", text).strip()


def _attachments(msg):
    files = []
    for part in msg.walk():
        filename = _decode(part.get_filename())
        if not filename:
            continue
        low = filename.lower()
        if low.endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif")):
            data = part.get_payload(decode=True)
            if data and len(data) < 25_000_000:
                files.append((filename, data))
    return files


def is_relevant(sender, subject, body, has_attachment, own_address=None):
    """Cheap filter so we don't send every newsletter to Claude."""
    s = subject.lower()
    if config.FORCE_TAG in s:
        return True, "tagged"
    addr = parseaddr(sender)[1].lower()
    own = (own_address or config.GMAIL_ADDRESS).lower()
    if own and addr == own and (s.startswith(("fwd", "wg:", "fw:")) or has_attachment):
        return True, "forwarded by you"
    domain = addr.split("@")[-1]
    for d in OFFICIAL_DOMAINS:
        if domain == d or domain.endswith("." + d):
            return True, f"official sender ({domain})"
    text = (s + " " + body[:3000].lower())
    hits = [k for k in KEYWORDS if k in text]
    if len(hits) >= 2 or (hits and has_attachment):
        return True, "keywords: " + ", ".join(hits[:3])
    return False, ""


def fetch_candidate_emails(processed_ids, max_emails=40, address=None, password=None):
    """Return new relevant emails as dicts. Emails are NOT marked as read."""
    own_address, _ = _creds(address, password)
    imap = _connect(address, password)
    try:
        imap.select("INBOX", readonly=True)
        since = (now() - timedelta(days=config.GMAIL_LOOKBACK_DAYS)).strftime("%d-%b-%Y")
        typ, data = imap.uid("search", None, f'(SINCE "{since}")')
        uids = data[0].split()[-max_emails:] if data and data[0] else []
        results = []
        for uid in reversed(uids):
            typ, msg_data = imap.uid("fetch", uid, "(BODY.PEEK[])")
            if typ != "OK" or not msg_data or not msg_data[0]:
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            message_id = msg.get("Message-ID", f"uid-{uid.decode()}").strip()
            if message_id in processed_ids:
                continue
            subject = _decode(msg.get("Subject", ""))
            sender = _decode(msg.get("From", ""))
            body = _body_text(msg)
            attachments = _attachments(msg)
            ok, reason = is_relevant(sender, subject, body, bool(attachments), own_address)
            results.append({
                "message_id": message_id, "subject": subject, "from": sender,
                "date": msg.get("Date", ""), "body": body, "attachments": attachments,
                "relevant": ok, "reason": reason,
            })
        return results
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def _drafts_folder(imap):
    typ, folders = imap.list()
    for line in folders or []:
        text = line.decode(errors="ignore")
        if "\\Drafts" in text:
            return text.split(' "/" ')[-1].strip()
    return '"[Gmail]/Drafts"'


def create_draft(to, subject, body, address=None, password=None):
    """Save an email draft in Gmail. You review and press Send yourself."""
    own_address, _ = _creds(address, password)
    msg = EmailMessage()
    msg["From"] = own_address
    msg["To"] = to or ""
    msg["Subject"] = subject
    msg.set_content(body)
    imap = _connect(address, password)
    try:
        folder = _drafts_folder(imap)
        typ, _ = imap.append(folder, "\\Draft", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        if typ != "OK":
            raise RuntimeError("Gmail refused the draft")
        return folder
    finally:
        try:
            imap.logout()
        except Exception:
            pass

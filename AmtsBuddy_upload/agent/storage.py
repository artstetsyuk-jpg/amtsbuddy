"""Tiny JSON storage: profile, document vault, cases and app state.

Both the Streamlit site and the background worker use these files, so every
write goes to a temp file first and is then swapped in (no half-written JSON).
"""
import json
import os
import re
import threading
import uuid
from datetime import datetime

from .config import DATA_DIR, TZ

PROFILE_FILE = DATA_DIR / "profile.json"
VAULT_FILE = DATA_DIR / "vault.json"
CASES_FILE = DATA_DIR / "cases.json"
STATE_FILE = DATA_DIR / "state.json"

DEFAULT_PROFILE = {
    "first_name": "", "last_name": "", "date_of_birth": "", "place_of_birth": "",
    "nationality": "", "sex": "", "passport_number": "", "passport_valid_until": "",
    "address_street": "", "address_zip": "", "address_city": "Wien", "address_country": "Österreich",
    "email": "", "phone": "", "university": "", "student_id": "", "study_programme": "",
    "social_security_number": "", "tax_number": "", "residence_permit_type": "",
    "residence_permit_valid_until": "", "language": "English",
}


def now():
    return datetime.now(TZ)


def _load(path, default):
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def _save(path, data):
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------- owner (who is using the app right now) ----------
# The website sets this at the start of every page run. "" = the single-user laptop setup.
_local = threading.local()


def set_owner(owner):
    _local.owner = owner or ""


def current_owner():
    return getattr(_local, "owner", "")


def _profile_file():
    owner = current_owner()
    if not owner:
        return PROFILE_FILE
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", owner)[:80]
    folder = DATA_DIR / "profiles"
    folder.mkdir(exist_ok=True)
    return folder / f"{safe}.json"


# ---------- profile ----------
def get_profile():
    profile = dict(DEFAULT_PROFILE)
    profile.update(_load(_profile_file(), {}))
    return profile


def save_profile(profile):
    _save(_profile_file(), profile)


# ---------- vault ----------
def _all_vault():
    return _load(VAULT_FILE, [])


def get_vault():
    owner = current_owner()
    return [d for d in _all_vault() if d.get("owner", "") == owner]


def add_vault_doc(doc_type, title, filename, valid_until=""):
    vault = _all_vault()
    doc = {
        "id": uuid.uuid4().hex[:8], "type": doc_type, "title": title,
        "filename": filename, "valid_until": valid_until,
        "uploaded_at": now().isoformat(timespec="seconds"), "owner": current_owner(),
    }
    vault.append(doc)
    _save(VAULT_FILE, vault)
    return doc


def delete_vault_doc(doc_id):
    owner = current_owner()
    _save(VAULT_FILE, [d for d in _all_vault() if not (d["id"] == doc_id and d.get("owner", "") == owner)])


# ---------- cases ----------
def get_cases():
    return _load(CASES_FILE, [])


def get_case(case_id):
    for c in get_cases():
        if c["id"] == case_id:
            return c
    return None


def save_case(case):
    cases = get_cases()
    for i, c in enumerate(cases):
        if c["id"] == case["id"]:
            cases[i] = case
            break
    else:
        cases.append(case)
    _save(CASES_FILE, cases)


def delete_case(case_id):
    _save(CASES_FILE, [c for c in get_cases() if c["id"] != case_id])


def next_case_number():
    cases = get_cases()
    return max([c.get("number", 0) for c in cases] + [0]) + 1


# ---------- state (telegram offset, chat id, processed emails) ----------
def get_state():
    return _load(STATE_FILE, {"telegram_offset": 0, "telegram_chat_id": "", "processed_message_ids": []})


def save_state(state):
    _save(STATE_FILE, state)

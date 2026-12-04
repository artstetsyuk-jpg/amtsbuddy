"""All AI calls. Works with three providers, chosen with AI_PROVIDER in .env:

- gemini  (Google, free tier – default)
- grok    (xAI, for the hackathon – OpenAI-compatible API)
- claude  (Anthropic)

The rest of the app only uses analyze_letter(), map_form_fields() and answer_question().
Files are passed around as neutral "parts": {"kind": "pdf"|"image"|"text", ...}.
"""
import base64
import io
import json
import re
import time

import requests
from PIL import Image

from . import config

VAULT_TYPES = {
    "passport": "Reisepass / Passport",
    "id_card": "Personalausweis / ID card",
    "residence_permit": "Aufenthaltstitel / Residence permit card",
    "meldezettel": "Meldezettel / Registration confirmation",
    "enrolment_confirmation": "Studienbestätigung / Enrolment confirmation",
    "study_success": "Studienerfolgsnachweis / Study success proof",
    "health_insurance": "Versicherungsnachweis / Health insurance proof",
    "rental_contract": "Mietvertrag / Rental contract",
    "financial_proof": "Finanzierungsnachweis, Kontoauszug / Proof of funds, bank statement",
    "income_proof": "Lohnzettel, Einkommensnachweis / Payslip, income proof",
    "birth_certificate": "Geburtsurkunde / Birth certificate",
    "photo": "Passfoto / Passport photo",
    "tax_document": "Steuerdokument, Steuernummer / Tax document",
    "payment_receipt": "Zahlungsbestätigung / Payment receipt",
    "other": "Sonstiges / Other",
}

ANALYSIS_SCHEMA = """{
  "is_official_letter": true,            // false if this is not a letter/email from an authority, university, student union (ÖH), insurer, landlord, bank or similar institution that needs action or understanding
  "authority": "",                       // e.g. "Stadt Wien – MA 35", "Finanzamt Österreich", "ÖGK", "Universität Wien", "ORF-Beitrags Service", "Hausverwaltung XY"
  "category": "",                        // one of: residence_permit, registration, tax, social_insurance, health, university, fine_penalty, payment_request, broadcasting_fee, housing, employment, bank, court, other
  "title": "",                           // short title in the TARGET language, max 8 words
  "reference_number": "",                // Geschäftszahl / Aktenzahl / Steuernummer etc., "" if none
  "letter_date": "",                     // YYYY-MM-DD or ""
  "deadline": "",                        // YYYY-MM-DD of the most important deadline, "" if none. If the letter says "within 14 days of delivery" and no delivery date is known, count from letter_date (or today if missing) and say so in deadline_note
  "deadline_note": "",                   // TARGET language, what the deadline is for and how it was calculated
  "urgency": "low",                      // low | medium | high (high = deadline < 14 days, money/penalty, or legal consequences)
  "summary": "",                         // TARGET language, 2-4 plain sentences: who wrote, what they want, by when
  "consequences_if_ignored": "",         // TARGET language, 1-2 sentences
  "payment": null,                       // or {"amount": "123.45", "currency": "EUR", "iban": "", "bic": "", "recipient": "", "payment_reference": ""}
  "required_documents": [                // documents the person must submit or show
    {"name_de": "", "name_translated": "", "vault_type": "passport", "note": ""}   // vault_type: one of VAULT_TYPES keys
  ],
  "next_steps": [                        // ordered, concrete, TARGET language
    {"step": "", "details": ""}
  ],
  "office": {"name": "", "address": "", "opening_hours": "", "phone": "", "email": "", "website": ""},   // only what you know; "" for unknown
  "reply_needed": false,                 // true if a written answer/email to the authority makes sense
  "reply_to": "",                        // email address to reply to, "" if unknown
  "reply_subject_de": "",                // formal German subject incl. reference number
  "reply_draft_de": "",                  // formal German email/letter text, signed with the person's name; use [PLATZHALTER] for unknown facts. "" if reply_needed is false
  "form": {"name": "", "url": ""},       // official form that must be filled, if any
  "calendar_title": "",                  // short German/English event title for the deadline, e.g. "MA 35: Unterlagen nachreichen"
  "confidence": "high"                   // high | medium | low – how sure you are about the reading
}"""



# ====================================================================== helpers
class AIError(RuntimeError):
    pass


def provider():
    return config.AI_PROVIDER if config.AI_PROVIDER in config.PROVIDER_KEYS else "gemini"


def ready():
    """(ok, message) – is the chosen AI provider configured?"""
    p = provider()
    if config.PROVIDER_KEYS[p]:
        return True, f"{p} · model {config.PROVIDER_MODELS[p]}"
    return False, f"AI_PROVIDER is '{p}' but {config.PROVIDER_KEY_NAMES[p]} is empty in .env"


def _extract_json(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise AIError("The AI did not return JSON:\n" + text[:500])
    return json.loads(text[start:end + 1])


def _to_jpeg(data, max_side=1800):
    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def file_to_content_block(data: bytes, filename: str):
    """Turn a file into a neutral part. Returns None if the type is unsupported."""
    name = filename.lower()
    if name.endswith(".pdf"):
        return {"kind": "pdf", "data": data, "name": filename}
    if name.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff")):
        return {"kind": "image", "data": _to_jpeg(data), "name": filename}
    if name.endswith((".txt", ".eml", ".html", ".htm")):
        return {"kind": "text", "text": data.decode("utf-8", errors="ignore")[:40000]}
    return None


def _pdf_text(data, max_chars=40000):
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((p.extract_text() or "") for p in reader.pages[:15])
    except Exception:
        return ""
    return text.strip()[:max_chars]


def _pdf_page_images(data, max_pages=4):
    """Render PDF pages to JPEG (for scanned PDFs on providers without native PDF support)."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return []
    images = []
    pdf = pdfium.PdfDocument(data)
    for i in range(min(len(pdf), max_pages)):
        pil = pdf[i].render(scale=1.6).to_pil()
        buf = io.BytesIO()
        pil.convert("RGB").save(buf, format="JPEG", quality=85)
        images.append(buf.getvalue())
    return images


def _post(url, headers, payload, timeout=180):
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=timeout)
    except requests.RequestException as e:
        raise AIError(f"Could not reach the AI service: {e}")
    if r.status_code >= 400:
        try:
            detail = r.json()
        except ValueError:
            detail = r.text[:500]
        raise AIError(f"AI request failed ({r.status_code}): {json.dumps(detail)[:600]}")
    return r.json()


# ====================================================================== Gemini
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
_gemini_model_cache = {}


def _gemini_pick_model():
    """If the configured model name doesn't exist (names change often), pick a Flash model automatically."""
    if "model" in _gemini_model_cache:
        return _gemini_model_cache["model"]
    r = requests.get(f"{GEMINI_BASE}/models", headers={"x-goog-api-key": config.GEMINI_API_KEY},
                     params={"pageSize": 200}, timeout=30)
    r.raise_for_status()
    names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    ranked = ([n for n in names if "flash" in n and "lite" not in n and "image" not in n and "tts" not in n]
              + [n for n in names if "flash" in n])
    if not ranked:
        raise AIError("No Gemini Flash model available for this key. Set GEMINI_MODEL in .env.")
    _gemini_model_cache["model"] = ranked[0]
    return ranked[0]


def _gemini(system, parts, max_tokens, json_mode):
    contents = []
    for p in parts:
        if p["kind"] == "text":
            contents.append({"text": p["text"]})
        else:
            mime = "application/pdf" if p["kind"] == "pdf" else "image/jpeg"
            contents.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(p["data"]).decode()}})
    payload = {
        "contents": [{"role": "user", "parts": contents}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
    }
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    headers = {"x-goog-api-key": config.GEMINI_API_KEY, "Content-Type": "application/json"}
    # Try the configured model; if it's busy (503/429) retry, then fall back to other free models.
    candidates = [_gemini_model_cache.get("model", config.GEMINI_MODEL)]
    for m in ("gemini-flash-latest", "gemini-flash-lite-latest"):
        if m not in candidates:
            candidates.append(m)
    data, last_error = None, None
    for model in candidates:
        for attempt in range(3):
            try:
                data = _post(f"{GEMINI_BASE}/models/{model}:generateContent", headers, payload, timeout=75)
                break
            except AIError as e:
                last_error = e
                msg = str(e)
                if "Could not reach" in msg:  # timeout / network: don't wait again on the same model
                    break
                if "(404)" in msg:
                    try:
                        model = _gemini_pick_model()
                        continue
                    except Exception:
                        break
                if "(503)" in msg or "(429)" in msg or "(500)" in msg:
                    time.sleep(2 + attempt * 3)
                    continue
                raise
        if data is not None:
            break
    if data is None:
        raise AIError(f"Gemini is busy right now (all free models tried). Wait a minute and try again. Last error: {last_error}")
    cands = data.get("candidates") or []
    if not cands:
        raise AIError(f"Gemini returned no answer: {json.dumps(data.get('promptFeedback', data))[:400]}")
    return "".join(part.get("text", "") for part in cands[0].get("content", {}).get("parts", []))


# ====================================================================== Grok (xAI, OpenAI-compatible)
def _grok(system, parts, max_tokens, json_mode):
    content = []
    for p in parts:
        if p["kind"] == "text":
            content.append({"type": "text", "text": p["text"]})
        elif p["kind"] == "image":
            content.append({"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + base64.b64encode(p["data"]).decode(), "detail": "high"}})
        else:  # PDF: send the text layer; if it's a scan, send page images
            text = _pdf_text(p["data"])
            if len(text) > 200:
                content.append({"type": "text", "text": f"PDF '{p.get('name', '')}' content:\n{text}"})
            else:
                for img in _pdf_page_images(p["data"]):
                    content.append({"type": "image_url", "image_url": {
                        "url": "data:image/jpeg;base64," + base64.b64encode(img).decode(), "detail": "high"}})
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": content})
    payload = {"model": config.GROK_MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": 0.2}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    data = _post("https://api.x.ai/v1/chat/completions",
                 {"Authorization": f"Bearer {config.XAI_API_KEY}", "Content-Type": "application/json"}, payload)
    return data["choices"][0]["message"]["content"] or ""


# ====================================================================== Claude
def _claude(system, parts, max_tokens, json_mode):
    import anthropic
    blocks = []
    for p in parts:
        if p["kind"] == "text":
            blocks.append({"type": "text", "text": p["text"]})
        else:
            mime = "application/pdf" if p["kind"] == "pdf" else "image/jpeg"
            btype = "document" if p["kind"] == "pdf" else "image"
            blocks.append({"type": btype, "source": {"type": "base64", "media_type": mime,
                                                    "data": base64.b64encode(p["data"]).decode()}})
    kwargs = {"model": config.CLAUDE_MODEL, "max_tokens": max_tokens,
              "messages": [{"role": "user", "content": blocks}]}
    if system:
        kwargs["system"] = system
    try:
        msg = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY).messages.create(**kwargs)
    except anthropic.APIError as e:
        raise AIError(f"Claude request failed: {e}")
    return "".join(b.text for b in msg.content if b.type == "text")


def complete(system, parts, max_tokens=4000, json_mode=False):
    """Send a prompt (system text + list of parts) to the chosen provider and return the text answer."""
    ok, msg = ready()
    if not ok:
        raise AIError(msg)
    fn = {"gemini": _gemini, "grok": _grok, "claude": _claude}[provider()]
    return fn(system, parts, max_tokens, json_mode)


# ====================================================================== tasks
def analyze_letter(content_blocks, language, profile, today_iso, source_note=""):
    """Read a letter (any authority) and return the structured analysis dict."""
    who = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip() or "the user"
    system = (
        "You are AmtsBuddy, an assistant that helps people in Austria (especially international "
        "students in Vienna) deal with official letters and emails: MA 35, Meldeamt, Finanzamt, ÖGK, "
        "universities, ORF-Beitrag, fines, landlords, banks, AMS, courts and others. "
        "You read the document carefully, never invent facts that are not in the letter, and you "
        "explain things simply. Use your general knowledge of Austrian administration only for "
        "next steps and office info, and keep that cautious. You are not a lawyer; for court or "
        "legal matters recommend professional advice (e.g. ÖH Beratung, Arbeiterkammer). "
        "Answer ONLY with valid JSON, no markdown."
    )
    keys = ("first_name", "last_name", "address_street", "address_zip", "address_city", "email",
            "phone", "student_id", "university")
    instructions = (
        f"Today is {today_iso}. TARGET language for explanations: {language}.\n"
        f"The person is {who}. Their saved profile (for the reply draft signature and context): "
        f"{json.dumps({k: v for k, v in profile.items() if v and k in keys}, ensure_ascii=False)}\n"
        f"{source_note}\n\n"
        f"Allowed vault_type values: {', '.join(VAULT_TYPES)}.\n\n"
        f"Return JSON with exactly this structure (comments explain the fields):\n{ANALYSIS_SCHEMA}"
    )
    text = complete(system, list(content_blocks) + [{"kind": "text", "text": instructions}],
                    max_tokens=8000, json_mode=True)
    result = _extract_json(text)
    for doc in result.get("required_documents", []) or []:
        if doc.get("vault_type") not in VAULT_TYPES:
            doc["vault_type"] = "other"
    return result


def map_form_fields(fields, profile, case):
    """Given the fillable fields of a PDF form, ask the AI which value goes in each field."""
    analysis = case.get("analysis", {})
    prompt = (
        "Fill an Austrian official PDF form for this person. For each form field, return the value "
        "to enter. Use ONLY data from the profile and the letter info. Leave fields you cannot fill "
        "with confidence out of the result. Dates in format DD.MM.YYYY. For checkboxes return "
        "the export value given in 'options' or 'Off'. For choice fields pick one of 'options'.\n\n"
        f"PROFILE:\n{json.dumps(profile, ensure_ascii=False)}\n\n"
        f"LETTER INFO:\n{json.dumps({k: analysis.get(k) for k in ('authority', 'reference_number', 'category', 'deadline', 'title')}, ensure_ascii=False)}\n\n"
        f"FORM FIELDS (name -> info):\n{json.dumps(fields, ensure_ascii=False)}\n\n"
        "Answer ONLY with a JSON object {\"field name\": \"value\", ...}."
    )
    return _extract_json(complete("", [{"kind": "text", "text": prompt}], max_tokens=4000, json_mode=True))


def answer_question(case, question, language):
    """Follow-up question about a case (used by Telegram and the website)."""
    prompt = (
        f"You helped with this official letter. Analysis:\n{json.dumps(case.get('analysis', {}), ensure_ascii=False)}\n\n"
        f"Vault check: {json.dumps(case.get('vault_check', {}), ensure_ascii=False)}\n\n"
        f"Question from the person: {question}\n\nAnswer briefly and practically in {language}, "
        "in plain text without markdown. If unsure, say so and tell them whom to ask."
    )
    return complete("", [{"kind": "text", "text": prompt}], max_tokens=1500).strip()

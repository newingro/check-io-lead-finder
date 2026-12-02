"""Controlli automatici sui messaggi prima che arrivino al commerciale.

Non sostituiscono la lettura di una persona (l'invio resta sempre manuale), ma fermano
gli errori più gravi: numeri non presenti nei dati, percentuali o prezzi, frasi vietate,
mancanza di chi siamo / come ci ha trovato / come dire no, lunghezze sbagliate.
"""

from __future__ import annotations

import re
from typing import Any

BANNED = [
    "360",
    "massimizz",
    "garantit",
    "garantisc",
    "commission",
    "provvigion",
    "percentual",
    "ultimi posti",
    "solo per oggi",
    "offerta limitata",
    "affrettat",
    "non perda questa",
    "occasione unica",
]
OPT_OUT = re.compile(
    r"(non\s+(la|ti|vi)\s+(ri)?contatter|non\s+(le|ti|vi)\s+scriver|(ri)?contattat[oa]\s+più|"
    r"preferisce\s+non|non\s+desidera|no,?\s+grazie)",
    re.IGNORECASE,
)
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
ONLY_B = re.compile(r"\b10\s*minuti\b", re.IGNORECASE)  # la chiacchierata è della versione B
ONLY_A = re.compile(r"analisi\s+gratuit", re.IGNORECASE)  # l'analisi gratuita è della versione A
READ_REVIEWS = re.compile(r"\b(ho|abbiamo)\s+lett[oe]\b[^.\n]{0,40}\brecension", re.IGNORECASE)
# "10 minuti", "24/7" e il numero ufficiale di CHECK-iO (+39 352 255 4502), che va nella firma delle email.
ALWAYS_ALLOWED = {"10", "24", "7", "39", "352", "255", "4502"}


def _lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in NUMBER.findall(text)}


def allowed_numbers(*sources: Any) -> set[str]:
    """Numeri che compaiono nei dati della struttura e nell'analisi: solo questi si possono citare."""
    found: set[str] = set(ALWAYS_ALLOWED)

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, bool) or value is None:
            return
        elif isinstance(value, (int, float)):
            text = f"{value}"
            found.add(text)
            if isinstance(value, float) and value.is_integer():
                found.add(str(int(value)))
        elif isinstance(value, str):
            found.update(_numbers(value))

    for source in sources:
        walk(source)
    return found


def _written_checks(label: str, text: str, sender: str, allowed: set[str], min_lines: int, max_lines: int) -> list[str]:
    problems: list[str] = []
    lower = text.lower()
    lines = _lines(text)
    if not min_lines <= len(lines) <= max_lines:
        problems.append(f"{label}: {len(lines)} righe (servono {min_lines}-{max_lines})")
    if "check-io" not in lower:
        problems.append(f"{label}: manca chi siamo (CHECK-iO)")
    elif "check-io" not in " ".join(lines[:2]).lower():
        problems.append(f"{label}: la presentazione di CHECK-iO va all'inizio")
    if not re.search(r"gestion|gestiam|gestisc|property manag", " ".join(lines[:3]).lower()):
        problems.append(f"{label}: presentaci all'inizio come property manager (gestione completa dell'appartamento)")
    if "pubblic" not in lower:
        problems.append(f"{label}: manca come l'abbiamo trovato (dati pubblici online)")
    if "google" in lower or re.search(r"\bmaps\b", lower):
        problems.append(f"{label}: non nominare Google o Maps")
    if re.search(r"alloggiati|istat|tassa di soggiorno", lower):
        problems.append(f"{label}: della burocrazia cita solo la registrazione CIN")
    if not OPT_OUT.search(text):
        problems.append(f"{label}: manca come dire no")
    first_name = sender.split()[0].lower() if sender.strip() else ""
    if first_name and first_name not in lower:
        problems.append(f"{label}: manca il nome di chi scrive")
    if "%" in text or "€" in text or "euro" in lower:
        problems.append(f"{label}: contiene percentuali o prezzi")
    for word in BANNED:
        if word in lower:
            problems.append(f"{label}: frase vietata «{word}»")
    unknown = sorted(n for n in _numbers(text) if n not in allowed)
    if unknown:
        problems.append(f"{label}: numeri non presenti nei dati ({', '.join(unknown)})")
    return problems


def _variant_checks(label: str, text: str, variant: str | None, reviews_read: int | None) -> list[str]:
    problems: list[str] = []
    if variant == "A" and ONLY_B.search(text):
        problems.append(f"{label}: versione A (analisi gratuita): non proporre i 10 minuti al telefono")
    if variant == "B" and ONLY_A.search(text):
        problems.append(f"{label}: versione B (chiacchierata di 10 minuti): non proporre l'analisi gratuita")
    if reviews_read == 0 and READ_REVIEWS.search(text):
        problems.append(f"{label}: nessuna recensione letta: non dire di averle lette")
    return problems


def check_messages(
    messages: dict[str, Any], *, sender: str, allowed: set[str], variant: str | None = None,
    reviews_read: int | None = None,
) -> list[str]:
    problems: list[str] = []
    whatsapp = str(messages.get("whatsapp") or "")
    problems += _written_checks("WhatsApp", whatsapp, sender, allowed, 5, 9)
    problems += _variant_checks("WhatsApp", whatsapp, variant, reviews_read)
    email = messages.get("email") or {}
    subject = str(email.get("oggetto") or "")
    body = str(email.get("corpo") or "")
    problems += _variant_checks("Email", subject + "\n" + body, variant, reviews_read)
    if not subject.strip() or len(subject) > 90:
        problems.append("Email: oggetto mancante o troppo lungo")
    problems += _written_checks("Email", body, sender, allowed, 5, 16)
    phone = messages.get("telefono") or {}
    if not str(phone.get("apertura") or "").strip():
        problems.append("Telefonata: manca la frase d'apertura")
    if len(phone.get("domande") or []) < 2:
        problems.append("Telefonata: servono 2 domande")
    objections = {o.get("obiezione") for o in phone.get("obiezioni") or []}
    if len(objections) < 4:
        problems.append("Telefonata: mancano risposte alle obiezioni tipiche")
    return problems


EMAIL_NOTE_MAX = 320
SENTENCE_END = re.compile(r"[.!?](?:\s|$)")


FORMAL = re.compile(
    r"\b(lei|la sua|il suo|le sue|i suoi|sua|suo|sue|suoi|le piacerebbe|aiutarla|affiancarla|contattarla|sentirla|"
    r"siete|gestite|avete|vostr[aoie]|darvi|aiutarvi|vi piacerebbe)\b",
    re.IGNORECASE,
)
NO_PORTALS = re.compile(r"\b(non|nessun\w*|senza)\b[^.]{0,60}\b(portal|piattaform)", re.IGNORECASE)


def check_email_note(
    note: str, *, allowed: set[str], reviews_read: int | None = None, platforms: list[str] | None = None
) -> list[str]:
    """La frase personalizzata dell'email (dopo «Ho trovato … tra gli annunci pubblici online.»)."""
    text = " ".join(note.split())
    lower = text.lower()
    if not text:
        return ["Nota email: vuota"]
    problems: list[str] = []
    if len(text) > EMAIL_NOTE_MAX:
        problems.append(f"Nota email: {len(text)} caratteri (massimo {EMAIL_NOTE_MAX})")
    if len(SENTENCE_END.findall(text)) > 2:
        problems.append("Nota email: al massimo 2 frasi")
    if "google" in lower or re.search(r"\bmaps\b|\bscheda\b", lower):
        problems.append("Nota email: non nominare Google, Maps o la scheda")
    if re.search(r"alloggiati|istat|tassa di soggiorno|\bcin\b", lower):
        problems.append("Nota email: niente burocrazia (la registrazione CIN è già nell'elenco dei servizi)")
    if re.search(r"pulizi|manutenz", lower):
        problems.append("Nota email: non parlare di pulizie o manutenzioni")
    if "%" in text or "€" in text or "euro" in lower:
        problems.append("Nota email: contiene percentuali o prezzi")
    if re.search(r"garant|guadagn|promett", lower):
        problems.append("Nota email: niente promesse, garanzie o guadagni")
    for word in BANNED:
        if word in lower and not word.startswith("garant"):
            problems.append(f"Nota email: frase vietata «{word}»")
    if reviews_read == 0 and READ_REVIEWS.search(text):
        problems.append("Nota email: nessuna recensione letta: non dire di averle lette")
    if FORMAL.search(text):
        problems.append("Nota email: dai del tu come il resto dell'email (niente lei, niente voi)")
    if platforms and NO_PORTALS.search(text):
        problems.append(f"Nota email: la struttura è già su {', '.join(platforms)}: non dire che non è sui portali")
    unknown = sorted(n for n in _numbers(text) if n not in allowed)
    if unknown:
        problems.append(f"Nota email: numeri non presenti nei dati ({', '.join(unknown)})")
    return problems

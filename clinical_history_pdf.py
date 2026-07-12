import json
import math
import os
from datetime import datetime

import fitz

TEMPLATE_PATH = os.path.join(os.path.dirname(__file__), "pdf_templates", "historia_clinica.pdf")

FONT = "helv"

FAMILY_HISTORY_ROWS = [
    "cardiovascular", "diabetes", "oncologico", "renal",
    "hepatico", "osteoporosis", "otro",
]
FAMILY_HISTORY_LABELS = {
    "cardiovascular": "Cardiovascular",
    "diabetes": "Diabetes",
    "oncologico": "Oncológico",
    "renal": "Renal",
    "hepatico": "Hepático",
    "osteoporosis": "Osteoporosis",
    "otro": "Otro",
}

# Coordenadas (en puntos PDF, origen arriba-izquierda) medidas directamente
# sobre la plantilla original en pdf_templates/historia_clinica.pdf.
_PAGE2_ROW_BOUNDS = [
    (63.79, 99.21), (99.21, 134.75), (134.75, 170.30), (170.30, 205.84),
    (205.84, 241.38), (241.38, 276.93), (276.93, 312.47),
]
_PAGE2_COL_BOUNDS = {
    "padre": (162.94, 297.75),
    "madre": (297.75, 432.56),
    "paciente": (432.56, 567.44),
}

_PAGE3_ROW_BOUNDS = [
    (61.92, 95.09), (95.09, 128.38), (128.38, 161.67), (161.67, 194.96),
    (194.96, 228.26), (228.26, 261.55), (261.55, 294.84), (294.84, 328.14),
    (328.14, 361.43), (361.43, 394.72), (394.72, 428.02), (428.02, 461.31),
    (461.31, 494.60), (494.60, 527.89),
]
_PAGE3_COL_BOUNDS = {
    "fecha": (28.44, 87.60),
    "diente": (87.60, 148.53),
    "diagnostico": (148.53, 236.75),
    "tratamiento": (236.75, 567.06),
}
_ROWS_PER_PAGE = len(_PAGE3_ROW_BOUNDS)


def _box(page, x0, y0, x1, y1, text, fontsize=9, align=0):
    if not text:
        return
    rect = fitz.Rect(x0, y0, x1, y1)
    page.insert_textbox(rect, str(text), fontsize=fontsize, fontname=FONT, align=align)


def _cell(page, col_bounds, row_bounds, text, fontsize=8, align=1, pad=3):
    x0, x1 = col_bounds
    y0, y1 = row_bounds
    _box(page, x0 + pad, y0 + pad, x1 - pad, y1 - pad, text, fontsize=fontsize, align=align)


def _format_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return value or ""


def generate(patient, history, treatment_entries):
    """Genera el PDF de historia clínica (bytes) llenando la plantilla real
    con los datos capturados. `history` y `patient` son dict-like (sqlite3.Row
    o dict)."""
    doc = fitz.open(TEMPLATE_PATH)

    # --- Página 1: datos generales + interrogatorio ---
    page1 = doc[0]
    _box(page1, 140, 220, 375, 252, patient["name"], fontsize=13)
    _box(page1, 440, 220, 567, 252, history.get("expediente_number", ""), fontsize=13)
    _box(page1, 75, 274, 128, 300, history.get("age", ""))
    _box(page1, 195, 274, 253, 300, history.get("occupation", ""))
    _box(page1, 312, 274, 567, 300, history.get("phone") or patient["phone"])
    _box(page1, 257, 303, 567, 328, history.get("emergency_contact", ""))
    _box(page1, 110, 332, 567, 358, history.get("referred_by", ""))
    _box(page1, 145, 361, 567, 388, history.get("reason_for_visit", ""))
    _box(page1, 90, 390, 567, 425, history.get("allergies", ""))
    _box(page1, 400, 505, 567, 530, history.get("q1_good_health", ""))
    _box(page1, 44, 580, 567, 628, history.get("q2_hospitalized", ""))
    _box(page1, 44, 655, 567, 765, history.get("q3_medical_treatment", ""))

    # --- Página 2: antecedentes familiares + anestesia/embarazo ---
    page2 = doc[1]
    try:
        family = json.loads(history.get("family_history") or "{}")
    except (json.JSONDecodeError, TypeError):
        family = {}
    for row_key, row_bounds in zip(FAMILY_HISTORY_ROWS, _PAGE2_ROW_BOUNDS):
        row_data = family.get(row_key, {}) if isinstance(family.get(row_key), dict) else {}
        for col_key, col_bounds in _PAGE2_COL_BOUNDS.items():
            _cell(page2, col_bounds, row_bounds, row_data.get(col_key, ""), fontsize=9)

    _box(page2, 360, 340, 567, 361, history.get("anesthesia_reaction", ""))

    pregnancy = history.get("pregnancy_status", "")
    if pregnancy == "si":
        page2.draw_oval(fitz.Rect(87, 360.8, 107.4, 376.8), color=(0, 0, 0), width=1)
        _box(page2, 188, 358, 270, 378, history.get("pregnancy_weeks", ""))
    elif pregnancy == "no":
        page2.draw_oval(fitz.Rect(104.5, 360.8, 126.8, 376.8), color=(0, 0, 0), width=1)

    # --- Página 3+: tabla de tratamientos (se duplica la plantilla si hay
    # más filas de las que caben en una página) ---
    entries = list(treatment_entries)
    pages_needed = max(1, math.ceil(len(entries) / _ROWS_PER_PAGE)) if entries else 1
    for _ in range(pages_needed - 1):
        doc.insert_pdf(doc, from_page=2, to_page=2, start_at=doc.page_count)

    for i, entry in enumerate(entries):
        page_index = 2 + (i // _ROWS_PER_PAGE)
        row_bounds = _PAGE3_ROW_BOUNDS[i % _ROWS_PER_PAGE]
        target_page = doc[page_index]
        _cell(target_page, _PAGE3_COL_BOUNDS["fecha"], row_bounds, _format_date(entry["entry_date"]))
        _cell(target_page, _PAGE3_COL_BOUNDS["diente"], row_bounds, entry["tooth"])
        _cell(target_page, _PAGE3_COL_BOUNDS["diagnostico"], row_bounds, entry["diagnosis"], align=0)
        _cell(target_page, _PAGE3_COL_BOUNDS["tratamiento"], row_bounds, entry["treatment"], align=0)

    output = doc.tobytes()
    doc.close()
    return output

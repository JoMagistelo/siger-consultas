"""Lectura local de HDG/RCE y conciliación conservadora de fuentes.

Los PDF nunca salen del equipo. PaddleOCR es optativo, con modelos locales
preinstalados; un documento digital se lee sin OCR.
"""
from dataclasses import dataclass, field, replace
from copy import deepcopy
from pathlib import Path
import os
import re
import sys

from cedula import normalizar, texto, presente

INSTITUCION = "Secretaría Anticorrupción y Buen Gobierno"
MESES = "ENE FEB MAR ABR MAY JUN JUL AGO SEP OCT NOV DIC".split()
RFC_RE = r"[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}"
CURP_RE = r"[A-Z]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d"
EMAIL = r"[\w.%+\-]+@[\w.\-]+\.[A-Za-z]{2,}"
DATE_M = re.compile(r"(" + "|".join(MESES) + r")\s*-\s*(\d{2})$")
MODELOS = ("PP-OCRv5_mobile_det", "latin_PP-OCRv5_mobile_rec")


@dataclass
class HDG:
    datos: dict = field(default_factory=dict)
    cedulas: list = field(default_factory=list)
    avisos: list = field(default_factory=list)


@dataclass(frozen=True)
class Credito:
    banco: str
    cuenta: str
    tipo: str
    activo: bool
    apertura: str = ""
    saldo: float | None = None
    reposicion: bool = False
    moneda: str = ""


@dataclass
class RCE:
    creditos: list = field(default_factory=list)
    nombre: str = ""
    rfc: str = ""
    avisos: list = field(default_factory=list)


def civil(value):
    n = normalizar(value)
    for clave, canon in (("solter", "Soltero (a)"), ("casad", "Casado(a)"),
                         ("divorciad", "Divorciado(a)"), ("concubin", "Concubinato"),
                         ("viud", "Viudo(a)"), ("union libre", "Unión Libre")):
        if clave in n:
            return canon
    return None


def _pdf(path):
    import fitz
    p = Path(path)
    if p.suffix.lower() != ".pdf" or p.stat().st_size > 60 * 1024**2:
        raise ValueError("Selecciona un PDF de hasta 60 MB.")
    doc = fitz.open(p)
    if doc.needs_pass or len(doc) > 50:
        doc.close()
        raise ValueError("El PDF está protegido o supera 50 páginas.")
    return doc


def _model_root():
    bases = [os.environ.get("PADDLEOCR_MODEL_ROOT"),
             Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "models" / "paddleocr",
             Path.home() / ".paddlex" / "official_models",
             Path(__file__).resolve().parent.parent / "estado-cuenta-engine" / "models" / "paddleocr",
             Path(__file__).resolve().parent.parent / "estado-cuenta-engine-master" / "models" / "paddleocr"]
    for root in filter(None, bases):
        root = Path(root)
        if all((root / m).is_dir() for m in MODELOS):
            return root
    raise ValueError("No se encontraron los modelos locales PaddleOCR. Configura PADDLEOCR_MODEL_ROOT según OCR_CEDULA.md.")


def _ocr(page):
    """Una inferencia por página; salida de cajas/texto, igual a la ruta de ECE."""
    root = _model_root()
    os.environ.update(PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="1", HF_HUB_OFFLINE="1",
                      TRANSFORMERS_OFFLINE="1", HF_DATASETS_OFFLINE="1")
    try:
        import numpy as np
        from paddleocr import PaddleOCR
    except ImportError as exc:
        raise ValueError("Instala el motor opcional requirements-ocr.txt (Python 3.12 o 3.13).") from exc
    motor = PaddleOCR(device="cpu", text_detection_model_name=MODELOS[0],
        text_detection_model_dir=str(root / MODELOS[0]), text_recognition_model_name=MODELOS[1],
        text_recognition_model_dir=str(root / MODELOS[1]), use_doc_orientation_classify=False,
        use_doc_unwarping=False, use_textline_orientation=False)
    pix = page.get_pixmap(dpi=300, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)[:, :, ::-1].copy()
    words = []
    for r in motor.predict(img):
        for label, poly, score in zip(r["rec_texts"], r["rec_polys"], r["rec_scores"]):
            if score >= .65 and label.strip():
                xs, ys = zip(*poly)
                words.append((min(xs), min(ys), max(xs), max(ys), label.strip()))
    # Agrupación por renglones y orden horizontal, no por orden de detección.
    bands = []
    for box in sorted(words, key=lambda b: (b[1]+b[3])/2):
        mid = (box[1]+box[3])/2
        if bands and abs(mid-bands[-1][0]) < max(8, (box[3]-box[1])*.65):
            bands[-1][1].append(box)
        else:
            bands.append((mid, [box]))
    return "\n".join(" ".join(b[4] for b in sorted(row, key=lambda b:b[0])) for _,row in bands)


def parse_hdg(texto_pdf):
    """Campos anclados a etiquetas; nunca toma correo institucional como personal."""
    h = HDG()
    # Homologar únicamente etiquetas y acentos; conservar contenido original.
    s = re.sub(r"[|]", " ", texto_pdf)
    s = re.sub(r"[ \t]+", " ", s)
    def field(label, stop=None):
        m = re.search(label + r"\s*:?\s*([^\n]+)", s, re.I)
        if not m:
            return ""
        value = m.group(1).strip(" :_")
        if stop:
            value = re.split(stop, value, maxsplit=1, flags=re.I)[0].strip(" :_")
        return value
    for key, pat in (("CURP", CURP_RE), ("RFC", RFC_RE)):
        m = re.search(r"\b"+key+r"\s*:?\s*("+pat+r")\b", s, re.I)
        if m:
            h.datos[key] = m.group(1).upper()
    for key, label, stop in (
        ("Nombre(s)", r"Nombre\s*\(?s\)?", r"Primer\s+apellido"),
        ("Apellido Paterno", r"Primer\s+apellido", r"Segundo\s+apellido"),
        ("Apellido Materno", r"Segundo\s+apellido", None),
        ("Área", r"Unidad\s+administrativa", None),
        ("Puesto", r"Nombre\s+del\s+puesto\s+o\s+cargo", r"Nivel\s+jer[aá]rquico"),
    ):
        value = field(label, stop)
        # El valor de Unidad administrativa suele ir en la siguiente fila.
        if key == "Área" and value:
            value = re.split(r"Nombre\s+del\s+puesto", value, flags=re.I)[0]
        if key == "Área":
            value = re.sub(r"^Secretar[ií][aá]\s+Anticorrupci[oó]n\s+y\s+Buen\s+Gobierno\s*", "", value, flags=re.I)
        if value:
            h.datos[key] = value.strip()
    value = civil(field(r"Estado\s+civil", r"No\.\s*Dependientes"))
    if value:
        h.datos["Estado civil"] = value
    for key, label in (("correo personal", r"Correo\s+electr[oóéè]nico\s+personal"),
                       ("Celular personal", r"No\.\s*celular\s*(?:\(\+52\))?"),
                       ("teléfono de casa", r"Tel\.\s*particular")):
        m = re.search(label, s, re.I)
        if not m:
            continue
        tail = s[m.end():].splitlines()[:2]
        if key == "correo personal":
            # Tras la etiqueta sólo una dirección (no tomar fila institucional).
            found = re.search(EMAIL, " ".join(tail))
            if found:
                h.datos[key] = found.group()
        else:
            if not tail:
                continue
            same = re.split(r"Correo\s+electr", tail[0], flags=re.I)[0]
            for line in (same, *tail[1:]):
                # Teléfono de exactamente 10 dígitos, espacios/guiones opcionales.
                found = re.search(r"(?<!\d)(?:\d[ \-]?){9}\d(?!\d)", line)
                if found:
                    h.datos[key] = re.sub(r"\D", "", found.group())
                    break
    acad = re.search(r"Escolaridad[\s\S]*?(?=Instituci[oó][nñ6]\s+o\s+entidad|Unidad\s+administrativa|Nombre\s+del\s+puesto)", s, re.I)
    if acad:
        h.cedulas = list(dict.fromkeys(re.findall(r"(?<!\d)\d{6,9}(?!\d)", acad.group())))
    for k in ("CURP", "RFC", "Estado civil", "Área", "Puesto", "correo personal", "Celular personal", "teléfono de casa"):
        if not h.datos.get(k):
            h.avisos.append(f"HDG: no se pudo verificar {k}.")
    return h


def leer_hdg(path, ocr=_ocr):
    with _pdf(path) as doc:
        pages = []
        for page in doc:
            content = page.get_text(sort=True)
            pages.append(content if len(content.strip()) >= 80 else ocr(page))
    result = parse_hdg("\n".join(pages))
    if not result.datos:
        raise ValueError("No se reconoció la Hoja de Datos Generales.")
    return result


def banco(value):
    n = normalizar(value)
    for words, canonical in ((("banorte", "mercantil del norte"), "banorte"),
        (("santander",), "santander"), (("bbva", "bancomer"), "bbva"),
        (("hsbc",), "hsbc"), (("banamex", "citibanamex"), "banamex"),
        (("scotiabank",), "scotiabank"), (("inbursa",), "inbursa")):
        if any(w in n for w in words):
            return canonical
    return re.sub(r"[^a-z0-9]", "", n)


def tipo(value):
    n = normalizar(value)
    if "tarjeta" in n and "credito" in n:
        return "tarjeta de credito"
    return n


def _lines(page):
    scale = 612 / page.rect.width
    return [(l["bbox"][0]*scale, l["bbox"][1]*scale,
             " ".join(s["text"] for s in l["spans"]).strip())
            for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])]


def _month(v):
    m = DATE_M.fullmatch(v.upper())
    return f"{MESES.index(m[1])+1:02d}/{int(m[2])+ (2000 if int(m[2]) < 70 else 1900)}" if m else ""


def _summary(lines):
    out = []
    for x,y,status in lines:
        if status not in ("ACTIVO", "CERRADO") or not 380 < x < 455:
            continue
        def col(a,b):
            return " ".join(t for xx,yy,t in sorted(lines) if a<=xx<b and abs(yy-y)<3)
        bank, account, kind = col(40,185), col(190,285), col(285,380)
        if bank and account and kind and len(account)>=4:
            out.append(Credito(bank, account, kind, status=="ACTIVO"))
    return out


def _details(lines, summaries):
    out = {}
    known = {c.cuenta: c for c in summaries}
    for x,y,account in lines:
        if not 40<=x<125 or account not in known:
            continue
        previous = [(yy,t) for xx,yy,t in lines if 40<=xx<125 and 0<y-yy<15]
        if not previous or banco(max(previous)[1]) != banco(known[account].banco):
            continue
        dates = [(abs(yy-y),yy,_month(t)) for xx,yy,t in lines if 126<=xx<155 and abs(yy-y)<25 and _month(t)]
        if not dates:
            continue
        _, ry, opening = min(dates)
        # Todas las cantidades de una fila comparten la ordenada de Apertura.
        balances = [t for xx,yy,t in lines if 303<=xx<335 and abs(yy-ry)<2 and re.fullmatch(r"-?[\d,]+(?:\.\d+)?",t)]
        money = float(balances[0].replace(",","")) if len(balances)==1 else None
        currency = next((t for xx,yy,t in lines if 205<=xx<230 and abs(yy-ry)<2), "")
        # Reposición se determina por clave explícita en el bloque de la cuenta.
        next_y = min((yy for xx,yy,t in lines if 40<=xx<125 and yy>y and t in known), default=y+180)
        repl = any(re.search(r"\bLS\s*=|EXTRAVIADA|ROBADA|REPOSICI[ÓO]N", t, re.I)
                   for xx,yy,t in lines if xx>460 and ry<=yy<next_y-10)
        out[account] = replace(known[account], apertura=opening, saldo=money, moneda=currency, reposicion=repl)
    return out


def leer_rce(path):
    with _pdf(path) as doc:
        lines = [_lines(p) for p in doc]
        plain = "\n".join(t for _,_,t in lines[0]) if lines else ""
    if "REPORTE DE CRÉDITO ESPECIAL" not in plain:
        raise ValueError("No se reconoció el Reporte de Crédito Especial digital. No se inferirán pasivos de un formato no reconocido.")
    name = re.search(r"Nombre:\s*([^\n]+)", plain)
    rfc = re.search(r"\b"+RFC_RE+r"\b", plain)
    summary = [c for page in lines if any("RESUMEN DE CRÉDITOS" in t for _,_,t in page) for c in _summary(page)]
    if not summary:
        raise ValueError("No se pudo leer el resumen del RCE.")
    details = {}
    for page in lines:
        if any("DETALLE DE CRÉDITOS" in t for _,_,t in page):
            details.update(_details(page, summary))
    records = [details.get(c.cuenta,c) for c in summary]
    warnings = [f"RCE: {sum(c.activo and not c.apertura for c in records)} créditos activos sin apertura legible."] if any(c.activo and not c.apertura for c in records) else []
    return RCE(records, name[1] if name else "", rfc.group() if rfc else "", warnings)


def _last4(v):
    s = texto(v)
    return s.zfill(4)[-4:] if s.isdigit() else s[-4:]


def _same(r, c):
    return banco(r.get("Institución"))==banco(c.banco) and tipo(r.get("Tipo"))==tipo(c.tipo) and _last4(r.get("Últimos 4 dígitos"))==_last4(c.cuenta)


def _identity(personales, hdg, rce):
    expected = " ".join(texto(personales.get(k)) for k in ("Nombre(s)","Apellido Paterno","Apellido Materno")).strip()
    if hdg:
        obtained = " ".join(texto(hdg.datos.get(k)) for k in ("Nombre(s)","Apellido Paterno","Apellido Materno")).strip()
        if obtained and all(hdg.datos.get(k) for k in ("Nombre(s)","Apellido Paterno","Apellido Materno")) and normalizar(obtained)!=normalizar(expected):
            raise ValueError("El nombre de la HDG no coincide con la evaluación. Revisa el archivo y el OCR.")
        for key in ("CURP","RFC"):
            if personales.get(key) and hdg.datos.get(key) and normalizar(personales[key])!=normalizar(hdg.datos[key]):
                raise ValueError(f"El {key} de la HDG no coincide con la evaluación.")
    if rce:
        if rce.nombre and sorted(normalizar(rce.nombre).split())!=sorted(normalizar(expected).split()):
            raise ValueError("El nombre del RCE no coincide con la evaluación.")
        known_rfc = (hdg.datos.get("RFC") if hdg else None) or personales.get("RFC")
        if known_rfc and rce.rfc and normalizar(known_rfc)!=normalizar(rce.rfc):
            raise ValueError("El RFC del RCE no coincide con el expediente.")


def conciliar(evaluacion, hdg=None, rce=None):
    _identity(evaluacion.personales, hdg, rce)
    personal = dict(evaluacion.personales)
    sec = deepcopy(evaluacion.secciones)
    avisos = list(evaluacion.avisos)
    if hdg:
        for k in ("CURP","RFC","Estado civil","Área","Puesto","correo personal","Celular personal","teléfono de casa"):
            if hdg.datos.get(k):
                personal[k] = hdg.datos[k]
        avisos.extend(hdg.avisos)
        sec["Cédulas profesionales"] = [{"Cedula": c} for c in hdg.cedulas]
    personal["Estado civil"] = civil(personal.get("Estado civil"))
    personal.update({"Institución": INSTITUCION, "Día de evaluación 1": None, "Día de evaluación 2": None, "Motivo":"Prueba Piloto"})
    if sec.get("Identificación"):
        sec["Identificación"][0].update(personal)
    if rce:
        avisos.extend(rce.avisos)
        active_by_account = {}
        for c in rce.creditos:
            if c.activo:
                key = (banco(c.banco), tipo(c.tipo), c.cuenta)
                previous = active_by_account.get(key)
                if not previous or (not previous.apertura and c.apertura):
                    active_by_account[key] = c
        active = list(active_by_account.values())
        # El mismo otorgante y mes/año de apertura no demuestran por sí
        # solos que dos créditos activos sean una sola cuenta.
        groups = {}
        for c in active:
            if c.apertura and tipo(c.tipo) == "tarjeta de credito":
                key = (banco(c.banco), tipo(c.tipo), c.apertura)
                groups[key] = groups.get(key,0)+1
        if any(n>1 for n in groups.values()):
            avisos.append("RCE: tarjetas activas del mismo banco y mes de apertura; verifica si son reposiciones o créditos distintos.")
        closed = [c for c in rce.creditos if not c.activo]
        rows = sec.setdefault("Pasivos financieros", [])
        sec["Créditos activos RCE"] = [{"Institución": c.banco, "Tipo": c.tipo, "Últimos 4 dígitos": _last4(c.cuenta), "Apertura": c.apertura, "Saldo final": c.saldo, "Moneda": c.moneda} for c in active]
        for c in active:
            exact = [r for r in rows if _same(r,c)]
            candidates = exact
            alias = False
            if not exact and c.apertura and tipo(c.tipo)=="tarjeta de credito":
                # Una tarjeta cerrada con misma apertura y banco puede ser una reposición.
                # Sólo relacionar si hay un único activo y una única declaración compatible.
                peers = [a for a in active if banco(a.banco)==banco(c.banco) and tipo(a.tipo)==tipo(c.tipo) and a.apertura==c.apertura]
                old = [o for o in closed if banco(o.banco)==banco(c.banco) and tipo(o.tipo)==tipo(c.tipo) and o.apertura==c.apertura and o.reposicion]
                candidates = [r for r in rows if any(_same(r,o) for o in old)] if len(peers)==1 else []
                alias = bool(candidates)
            note = f"Fecha de apertura (RCE): {c.apertura}" if c.apertura else "Apertura no legible en RCE"
            if len(candidates)==1:
                r = candidates[0]
                extra = ("; Posible reposición de tarjeta; verificar terminación vigente " + _last4(c.cuenta)) if alias else ""
                r["Observación"] = "; ".join(filter(None, (r.get("Observación"), note+extra)))
            elif len(candidates)>1:
                avisos.append("RCE: coincidencia ambigua para un crédito activo; no se asignó automáticamente.")
            else:
                # No deduplicar créditos activos distintos sólo por mes/banco.
                rows.append({"Institución":c.banco,"Tipo":c.tipo.capitalize(),"Últimos 4 dígitos":_last4(c.cuenta),
                             "Saldo final":c.saldo if c.moneda in ("","MX","MXN") else None,
                             "Observación":note+"; No reportado en la evaluación socioeconómica" + (f"; Moneda RCE: {c.moneda}" if c.moneda not in ("","MX","MXN") else "")})
    return replace(evaluacion, personales=personal, secciones=sec, avisos=avisos)

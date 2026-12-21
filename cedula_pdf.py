"""Lectura local de HDG/RCE y conciliación conservadora de fuentes.

Los PDF nunca salen del equipo. PaddleOCR es optativo, con modelos locales
preinstalados; un documento digital se lee sin OCR.
"""
from dataclasses import dataclass, field, replace
from copy import deepcopy
from pathlib import Path
import re

from cedula import normalizar, texto, presente

INSTITUCION = "Secretaría Anticorrupción y Buen Gobierno"
MESES = "ENE FEB MAR ABR MAY JUN JUL AGO SEP OCT NOV DIC".split()
RFC_RE = r"[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}"
CURP_RE = r"[A-Z]{4}\d{6}[HM][A-Z]{5}[A-Z0-9]\d"
EMAIL = r"[\w.%+\-]+@[\w.\-]+\.[A-Za-z]{2,}"
DATE_M = re.compile(r"(" + "|".join(MESES) + r")\s*-\s*(\d{2})$")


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


def _ocr(page):
    """Una inferencia por página con el runtime local de PaddleOCR."""
    from ocr_runtime import leer_png
    return leer_png(page.get_pixmap(dpi=300, alpha=False).tobytes("png"))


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
    """Read summary rows relative to their status, not a single page margin.

    The number may wrap inside the account column. Stop at the update row,
    never at the following credit or the payroll annotations.
    """
    out = []
    for x, y, status in sorted(lines, key=lambda v: (v[1], v[0])):
        status = normalizar(status)
        if status not in ("activo", "cerrado") or not 380 < x < 455:
            continue
        end = min((yy for xx, yy, t in lines
                   if y + 3 < yy < y + 35 and
                   (normalizar(t).startswith("actualizado:") or
                    normalizar(t).startswith("saldo actual:"))), default=y + 3)

        def col(a, b, join=" "):
            return join.join(t for xx, yy, t in sorted(lines, key=lambda v: (v[1], v[0]))
                             if a <= xx < b and y - 4 < yy < end
                             and not re.fullmatch(r"\d+\.", t))

        bank = col(24, 185)
        account = re.sub(r"\s+", "", col(185, 285, ""))
        kind = col(285, 380)
        if not bank or not kind or len(account) < 4:
            # A partially parsed table is not a validated RCE.
            raise ValueError("RCE: una fila del resumen está incompleta; revisa el PDF digital.")
        out.append(Credito(bank, account, kind, status == "activo"))
    return out


def _details(lines, summaries):
    """Join full account identifiers and read the amount/opening columns.

    Apertura is anchored to the local column header. The same report may
    contain several repeated detail headers and separate credit sections.
    """
    out = {}
    known = {c.cuenta: c for c in summaries}
    # Do not accidentally join an ambiguous account from two issuers.
    ambiguous = {c.cuenta for c in summaries
                 if any(o.cuenta == c.cuenta and banco(o.banco) != banco(c.banco)
                        for o in summaries)}
    headers = sorted((yy, xx) for xx, yy, t in lines if normalizar(t) == "apertura")
    for x, y, line in lines:
        account = re.sub(r"\s+", "", line)
        if not 24 <= x < 120 or account not in known or account in ambiguous:
            continue
        previous = [(yy, t) for xx, yy, t in lines if abs(xx-x) < 8 and 0 < y-yy < 15]
        if not previous or banco(max(previous)[1]) != banco(known[account].banco):
            continue
        # Some PDFs shift the opening column left; use its repeated header.
        head = max(((yy, xx) for yy, xx in headers if yy < y), default=None)
        opening_x = head[1] if head else 134
        # Some PDF generators merge adjacent month cells into a single span.
        def first_month(t):
            m = re.match(r"([A-Z]{3}\s*-\s*\d{2})(?:\s|$)", t.upper())
            return _month(m[1]) if m else ""
        dates = [(yy, first_month(t)) for xx, yy, t in lines
                 if abs(xx-opening_x) < 9 and y-2 <= yy < y+25 and first_month(t)]
        if not dates:
            continue
        ry, opening = min(dates)
        # Anchor the current balance and currency to the same row as Apertura.
        balance_x = min((xx for xx, yy, t in lines
                         if head and abs(yy-head[0]) < 4 and normalizar(t) == "saldo"),
                        default=318)
        currency_x = min((xx for xx, yy, t in lines
                          if head and abs(yy-head[0]) < 4 and normalizar(t) == "moneda"),
                         default=212)
        balances = [t for xx, yy, t in lines if balance_x-13 <= xx < balance_x+13
                    and abs(yy-ry)<2 and re.fullmatch(r"-?[\d,]+(?:\.\d+)?", t)]
        money = float(balances[0].replace(",", "")) if len(balances) == 1 else None
        currency = next((t for xx, yy, t in lines if abs(xx-currency_x)<15 and abs(yy-ry)<2
                         and re.fullmatch(r"[A-Z]{2,3}", t)), "")
        # Reposición se determina por clave explícita en el bloque de la cuenta.
        next_y = min((yy for xx, yy, t in lines if 24<=xx<120 and yy>y and
                      re.sub(r"\s+", "", t) in known), default=y+180)
        repl = any(re.search(r"\bLS\s*=|EXTRAVIADA|ROBADA|REPOSICI[ÓO]N", t, re.I)
                   for xx, yy, t in lines if xx>460 and ry<=yy<next_y-10)
        out[account] = replace(known[account], apertura=opening, saldo=money,
                               moneda=currency, reposicion=repl)
    return out


def leer_rce(path):
    with _pdf(path) as doc:
        lines = [_lines(p) for p in doc]
        plain = "\n".join(t for _,_,t in lines[0]) if lines else ""
    if "reporte de credito especial" not in normalizar(plain):
        raise ValueError("No se reconoció el Reporte de Crédito Especial digital. No se inferirán pasivos de un formato no reconocido.")
    name = re.search(r"Nombre:\s*([^\n]+)", plain)
    rfc = re.search(r"\b"+RFC_RE+r"\b", plain)
    summary = [c for page in lines if any("resumen de creditos" in normalizar(t) for _,_,t in page) for c in _summary(page)]
    if not summary:
        raise ValueError("No se pudo leer el resumen del RCE.")
    details = {}
    for page in lines:
        if any("detalle de creditos" in normalizar(t) for _,_,t in page):
            details.update(_details(page, summary))
    # Preserve each summary status and issuer, even if an account is repeated.
    records = [replace(c, apertura=d.apertura, saldo=d.saldo, moneda=d.moneda,
                       reposicion=d.reposicion)
               if (d := details.get(c.cuenta)) is not None else c for c in summary]
    warnings = []
    for field, label in (("apertura", "apertura"), ("saldo", "saldo"), ("moneda", "moneda")):
        missing = sum(c.activo and getattr(c, field) in (None, "") for c in records)
        if missing:
            warnings.append(f"RCE: {missing} créditos activos sin {label} legible.")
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
        incomplete = any(a.startswith("Pasivos financieros:") for a in evaluacion.avisos)
        declaration_note = ("No localizado en el detalle disponible de la evaluación socioeconómica; "
                            "la declaración de pasivos está incompleta, verificar"
                            if incomplete else "No reportado en la evaluación socioeconómica")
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
                             "Observación":note+"; "+declaration_note + (f"; Moneda RCE: {c.moneda}" if c.moneda not in ("","MX","MXN") else "")})
    return replace(evaluacion, personales=personal, secciones=sec, avisos=avisos)

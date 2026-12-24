"""Identificación por contenido de los cuatro documentos del expediente."""
from dataclasses import dataclass
from pathlib import Path

from cedula import _leer_libro, extraer, validar_plantilla, normalizar, texto
from cedula_pdf import _pdf, _ocr, parse_hdg, leer_rce, partes_nombre, _identity, IdentidadPendiente, DiscrepanciaRFC, DiscrepanciaCURP

TIPOS = {
    "evaluation": "Evaluación socioeconómica (CSE)",
    "template": "Formato de cédula",
    "hdg": "Hoja de datos generales (HDG)",
    "rce": "Reporte de crédito especial (RCE)",
}


@dataclass(frozen=True)
class Documento:
    tipo: str
    ruta: Path
    datos: object


def es_hdg(contenido):
    n = normalizar(contenido)
    labels = ("curp", "rfc", "primer apellido", "segundo apellido", "estado civil",
              "unidad administrativa", "nombre del puesto", "correo electronico personal")
    count = sum(label in n for label in labels)
    return count >= 4 or ("hoja de datos generales" in n and count >= 2)


def identificar(path, *, ocr=_ocr):
    """No decide por el nombre de archivo. La HDG escaneada sólo pasa una vez por OCR."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".xlsx", ".xlsm"):
        w = _leer_libro(path, datos=True)
        try:
            is_cse = all(s in w.sheetnames for s in ("Entorno Social", "Datos Económicos", "Combos"))
        finally:
            w.close()
        if is_cse:
            return Documento("evaluation", path, extraer(path))
        if ext == ".xlsx":
            return Documento("template", path, validar_plantilla(path))
        raise ValueError("Excel no reconocido como evaluación o formato de cédula.")
    if ext != ".pdf":
        raise ValueError("Formato no compatible; el expediente admite PDF, XLSX y XLSM.")
    with _pdf(path) as doc:
        if not len(doc):
            raise ValueError("PDF vacío.")
        first = doc[0].get_text(sort=True)
        is_rce = "reporte de credito especial" in normalizar(first)
        if not is_rce:
            if len(first.strip()) < 80:
                first = ocr(doc[0])
            if "reporte de credito especial" in normalizar(first):
                raise ValueError("Se identificó un RCE escaneado; se necesita el RCE digital para leer sus tablas con precisión.")
            if not es_hdg(first):
                raise ValueError("No se identificó una HDG ni un RCE compatible en el PDF.")
            pages = [first]
            for page in list(doc)[1:]:
                content = page.get_text(sort=True)
                pages.append(content if len(content.strip()) >= 80 else ocr(page))
            hdg = parse_hdg("\n".join(pages))
            if not hdg.datos:
                raise ValueError("Se identificó la HDG, pero no se pudieron extraer sus datos.")
            return Documento("hdg", path, hdg)
    return Documento("rce", path, leer_rce(path))


def clasificar_lote(paths, *, lector=identificar):
    """Devuelve exactamente un archivo de cada clase; conflictos requieren elegir."""
    groups = {}
    errors = []
    seen = set()
    for raw in paths:
        path = Path(raw)
        key = path.resolve()
        if key in seen:
            continue
        seen.add(key)
        try:
            d = lector(path)
            groups.setdefault(d.tipo, []).append(d)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "No fue posible leer el archivo."
            errors.append(f"{path.name}: {reason}")
    result = {}
    for kind, docs in groups.items():
        if len(docs) == 1:
            result[kind] = docs[0]
        else:
            errors.append(f"Hay {len(docs)} archivos de {TIPOS[kind]}. Selecciona sólo el correcto: "
                          + ", ".join(d.ruta.name for d in docs))
    return result, errors


def _name(personales):
    return normalizar(" ".join(texto(personales.get(k)) for k in
                     ("Nombre(s)", "Apellido Paterno", "Apellido Materno")))


def _equal_id(a, b):
    return bool(a and b and normalizar(a) == normalizar(b))


def verificar_complemento(evaluation, kind, document, hdg=None, rce=None, *, confirmar_rfc=False, curp_elegida=None):
    """Exigir al menos una coincidencia positiva; rechazar contradicciones."""
    e = evaluation.personales
    if kind == "hdg":
        h = document.datos
        corrected = _identity(e, document, rce, confirmar_rfc=confirmar_rfc, curp_elegida=curp_elegida)
        positive = corrected or bool(all(partes_nombre(h)) and partes_nombre(e) == partes_nombre(h))
        positive |= any(_equal_id(e.get(k), h.get(k)) for k in ("CURP", "RFC"))
    elif kind == "rce":
        positive = bool(_name(e) and document.nombre and
                        sorted(_name(e).split()) == sorted(normalizar(document.nombre).split()))
        positive |= _equal_id((hdg.datos.get("RFC") if hdg else None) or e.get("RFC"), document.rfc)
        _identity(e, hdg, document, confirmar_rfc=confirmar_rfc, curp_elegida=curp_elegida)
    else:
        raise ValueError("Complemento desconocido.")
    if not positive:
        raise ValueError("No se pudo verificar que el documento pertenezca a esta evaluación. Revisa identidad y OCR.")


def resolver_complementos(evaluation, hdgs, rces, *, pareja_confirmada=None, pareja_curp_confirmada=None):
    """Selecciona una pareja compatible (nuevos primero), o sólo documentos válidos.

    Las listas contienen Documento(s) nuevos y previamente aceptados. Una HDG
    pendiente de corroboración se conserva aparte y nunca se usa para exportar.
    """
    if evaluation is None:
        return ({k: docs[0] for k, docs in (("hdg", hdgs), ("rce", rces)) if docs}, None, [])
    valid_rces = []
    failures = {}
    for i, r in enumerate(rces):
        try:
            verificar_complemento(evaluation, "rce", r.datos)
            valid_rces.append((i, r))
        except ValueError as exc:
            failures[("rce", i)] = str(exc)

    # Probar las parejas completas antes de tomar decisiones por separado.
    # Esto hace que cargar RCE y HDG juntos o en distinto orden dé igual.
    chosen = {}
    pending = None
    review_pair = None
    for i, h in enumerate(hdgs):
        for j, r in enumerate(rces):
            try:
                confirmed = bool(pareja_confirmada and pareja_confirmada[0] is h.datos
                                 and pareja_confirmada[1] is r.datos)
                curp_elegida = (pareja_curp_confirmada[2] if pareja_curp_confirmada
                                and pareja_curp_confirmada[0] is h.datos
                                and pareja_curp_confirmada[1] is r.datos else None)
                verificar_complemento(evaluation, "hdg", h.datos, rce=r.datos,
                                      confirmar_rfc=confirmed, curp_elegida=curp_elegida)
                verificar_complemento(evaluation, "rce", r.datos, hdg=h.datos,
                                      confirmar_rfc=confirmed, curp_elegida=curp_elegida)
                chosen = {"hdg": h, "rce": r}
                break
            except ValueError as exc:
                if isinstance(exc, (DiscrepanciaRFC, DiscrepanciaCURP)) and review_pair is None:
                    review_pair = (h, r)
                failures[("hdg", i)] = str(exc)
                failures[("rce", j)] = str(exc)
        if chosen:
            break
    if not chosen and review_pair:
        pending, r = review_pair
        # RCE se mantiene prevalidado por la CSE; HDG no se usa hasta confirmar.
        if any(r is valid for _, valid in valid_rces):
            chosen = {"rce": r}
        else:
            pending = None
    if not chosen:
        for i, h in enumerate(hdgs):
            try:
                verificar_complemento(evaluation, "hdg", h.datos)
                chosen["hdg"] = h
                pending = None
                break
            except IdentidadPendiente as exc:
                if pending is None:
                    pending = h
                failures.setdefault(("hdg", i), str(exc))
            except ValueError as exc:
                failures[("hdg", i)] = str(exc)
        if "hdg" not in chosen and valid_rces:
            chosen["rce"] = valid_rces[0][1]

    errors = []
    for k, docs in (("hdg", hdgs), ("rce", rces)):
        if docs and chosen.get(k) is not docs[0]:
            message = failures.get((k, 0), "No se pudo corroborar con los otros documentos.")
            errors.append(f"{docs[0].ruta.name}: {message}")
    return chosen, pending, errors

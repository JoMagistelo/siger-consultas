"""Lectura de respuestas AJAX ordinarias de SIGER y diagnóstico sin datos personales."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

EMPRESAS = "formValores:dataTableCaratula"
SOCIOS = "formAltaSocio:tablaSocios"
BUSCAR = "formValores:consultaa"
ABRIR_SOCIOS = "revisarFmeForm:j_idt224"
FUENTES = {
    BUSCAR: "buscar",
    EMPRESAS: "empresas",
    "formValores:revisarFme": "ficha_publica",
    ABRIR_SOCIOS: "abrir_socios",
    SOCIOS: "socios",
    "formAltaSocio:j_idt140": "cerrar_socios",
    "revisarFmeForm:j_idt261": "regresar",
}
UPDATES = {
    EMPRESAS: "empresas",
    EMPRESAS + "_data": "empresas_filas",
    "formValores:panelBotones": "botones",
    "revisarFmeForm": "ficha",
    SOCIOS: "socios",
    SOCIOS + "_data": "socios_filas",
    "formAltaSocio": "formulario_socios",
    "dialogAltaSocio": "modal_socios",
    "javax.faces.ViewState": "estado_jsf",
}
MAX_XML = 8_000_000


def origen_rpc(url):
    try:
        p = urlsplit(url)
        return (p.scheme == "https" and p.hostname == "rpc.economia.gob.mx"
                and p.port in (None, 443) and p.path.startswith("/siger2/"))
    except ValueError:
        return False


def solicitud(request):
    """Solo metadatos permitidos. No devolver URL, valores de búsqueda o ViewState."""
    try:
        if (request.method != "POST" or request.resource_type not in ("xhr", "fetch")
                or not origen_rpc(request.url)):
            return None
        params = parse_qs(request.post_data or "", max_num_fields=300)
        source = params.get("javax.faces.source", [""])[0]
        if source not in FUENTES:
            return None
        info = {"operacion": FUENTES[source]}
        # Solo parámetros numéricos declarados de los dos paginadores conocidos.
        for tabla, etiqueta in ((EMPRESAS, "empresas"), (SOCIOS, "socios")):
            for sufijo in ("first", "rows"):
                v = params.get(tabla + "_" + sufijo, [""])[0]
                if re.fullmatch(r"\d{1,7}", v):
                    info[etiqueta + "_" + sufijo] = int(v)
        return info
    except Exception:
        return None


class Filas(HTMLParser):
    """Leer exclusivamente el tbody conocido; no interpretar scripts ni formularios."""
    def __init__(self, tabla, fragmento=False, contar=False):
        super().__init__(convert_charrefs=True)
        self.tabla = tabla
        self.fragmento = fragmento
        self.contar = contar
        self.activo = fragmento
        self.encontrado = fragmento
        self.filas = []
        self.fila = None
        self.celda = None
        self.ignorar = 0
        self.invalida = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tbody":
            if a.get("id") == self.tabla + "_data":
                if self.encontrado and not self.fragmento:
                    self.invalida = True
                self.activo = self.encontrado = True
            elif self.activo:
                self.invalida = True
        if not self.activo:
            return
        if tag in ("script", "style"):
            self.ignorar += 1
        if self.ignorar:
            return
        if tag == "tr":
            if self.fila is not None:
                self.invalida = True
            if "ui-datatable-empty-message" in a.get("class", "").split():
                return
            self.fila = []
        elif tag == "td" and self.fila is not None:
            if self.celda is not None:
                self.invalida = True
            self.celda = []
        elif tag == "br" and self.celda is not None:
            self.celda.append(" ")

    def handle_data(self, data):
        if self.celda is not None and not self.ignorar and not self.contar:
            # Excluir CURP y fecha de nacimiento de socios, incluso del parser.
            if self.tabla != SOCIOS or len(self.fila) not in (6, 9):
                self.celda.append(data)

    def handle_endtag(self, tag):
        if not self.activo:
            return
        if tag in ("script", "style") and self.ignorar:
            self.ignorar -= 1
        if self.ignorar:
            return
        if tag == "td" and self.celda is not None:
            self.fila.append("".join(self.celda).strip())
            self.celda = None
        elif tag == "tr" and self.fila is not None:
            self.filas.append(self.fila)
            self.fila = None
        elif tag == "tbody":
            self.activo = False


def updates_xml(cuerpo):
    if not isinstance(cuerpo, str) or len(cuerpo) > MAX_XML:
        raise ValueError("Respuesta fuera del límite de análisis.")
    raiz = ET.fromstring(cuerpo)
    if raiz.tag != "partial-response" or raiz.find("error") is not None or raiz.find("redirect") is not None:
        raise ValueError("Respuesta AJAX no válida para lectura.")
    return [(u.get("id", ""), u.text or "") for u in raiz.findall("./changes/update")]


def filas_xml(cuerpo, tabla, *, contar=False):
    """No inventar filas: únicamente el cuerpo de tabla devuelto por SIGER."""
    halladas = []
    for id_, html in updates_xml(cuerpo):
        if id_ not in (tabla, tabla + "_data", "formAltaSocio", "dialogAltaSocio",
                       "revisarFmeForm", "formValores"):
            continue
        # PrimeFaces puede actualizar el ID de la tabla con solo sus <tr>.
        # El diagnóstico real mostró ese ID sin un tbody reconocible.
        fragmento = id_ == tabla + "_data" or (
            id_ == tabla and re.match(r"^\s*<tr(?:\s|>)", html, re.I) is not None)
        parser = Filas(tabla, fragmento=fragmento, contar=contar)
        parser.feed(html)
        parser.close()
        if parser.encontrado:
            if parser.invalida or parser.fila is not None or parser.celda is not None:
                raise ValueError("Estructura de filas ambigua.")
            halladas.append(parser.filas)
    if len(halladas) > 1:
        raise ValueError("Más de un cuerpo de tabla en la respuesta.")
    return halladas[0] if halladas else None


def resumen_xml(cuerpo):
    """Solo conteos, tamaños y componentes conocidos, sin texto de las filas."""
    updates = updates_xml(cuerpo)
    info = {"xml_valido": True, "actualizaciones_totales": len(updates),
            "componentes": [UPDATES[i] for i, _ in updates if i in UPDATES]}
    for tabla, nombre in ((EMPRESAS, "empresas"), (SOCIOS, "socios")):
        try:
            filas = filas_xml(cuerpo, tabla, contar=True)
        except ValueError:
            info[nombre + "_estructura_ambigua"] = True
            continue
        if filas is not None:
            info[nombre + "_filas_respuesta"] = len(filas)
        if filas is not None:
            # El total puede aparecer en la configuración de la tabla completa.
            for id_, html in updates:
                if id_ == tabla:
                    m = re.search(r"\browCount\s*:\s*(\d{1,7})\b", html)
                    if not m:
                        m = re.search(r"\(\s*(\d{1,7})\s+registros\s*\)", html, re.I)
                    if m:
                        info[nombre + "_total_anunciado"] = int(m.group(1))
    return info


def resumen_peticion(request):
    info = solicitud(request)
    if info is None:
        return None
    try:
        response = request.response()
        if response is None:
            return dict(info, respuesta="ausente")
        info["http"] = response.status
        if not origen_rpc(response.url) or response.status != 200:
            return info
        timing = request.timing
        if timing.get("responseEnd", -1) >= 0:
            info["ms"] = round(timing["responseEnd"])
        cuerpo = response.text()
        info["caracteres_respuesta"] = len(cuerpo)
        info.update(resumen_xml(cuerpo))
    except Exception:
        info["xml_valido"] = False
    return info


def socios_completos_respuesta(requests, frame, total, primeras, convertir, header):
    """Fast path: aceptar solo respuesta de apertura pública, con identidad y total comprobados.

    Se exige coincidencia de las filas inicialmente visibles; si no puede
    demostrarse que el servidor ya entregó la tabla completa, no se usa.
    """
    if total <= len(primeras):
        return None
    for request in reversed(requests):
        try:
            meta = solicitud(request)
            if not meta or meta["operacion"] != "abrir_socios" or request.frame != frame:
                continue
            response = request.response()
            if response is None or response.status != 200 or not origen_rpc(response.url):
                continue
            filas = filas_xml(response.text(), SOCIOS)
            if filas is None or len(filas) != total:
                continue
            completos = convertir({"header": header, "rows": filas}, SOCIOS, total)
            if completos[:len(primeras)] == primeras and len(completos) == total:
                return completos
        except Exception:
            continue
    return None

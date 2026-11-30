"""Nómina APF: consultas públicas mediante el formulario y captura de JSON.
No obtiene claves, cookies ni tokens; no reutiliza la sesión de SIGER.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import math
import sys
import unicodedata
from pathlib import Path

URL = "https://nominatransparente.rhnet.gob.mx/nomina-APF"
API = "https://services.buengobierno.gob.mx/nomina/consultas/"


def normalizar(nombre):
    """Criterio de Nómina APF sin diacríticos; no altera datos devueltos."""
    texto = unicodedata.normalize("NFD", " ".join(str(nombre).split()).upper())
    return "".join(c for c in texto if not unicodedata.combining(c))


def preparar_nombres(texto):
    # Conserva el orden y evita consultas idénticas.
    return list(dict.fromkeys(normalizar(n) for n in texto.splitlines() if n.strip()))


@dataclass
class Resultado:
    consulta: str
    estado: str = "PENDIENTE"
    total: int | None = None
    detalles: list[dict] = field(default_factory=list)
    observacion: str = ""
    fecha: str = ""


def analizar_respuesta(datos):
    if not isinstance(datos, dict) or datos.get("errors"):
        raise ValueError("Error de respuesta GraphQL")
    contenido = datos.get("data")
    bloque = contenido.get("consultaNominaPorNombre") if isinstance(contenido, dict) else None
    if not isinstance(bloque, dict):
        raise ValueError("Respuesta sin resultados verificables")
    total = bloque.get("servPubTotalSector")
    filas = bloque.get("listDtoServidorPublicoDto")
    if type(total) is not int or total < 0 or not isinstance(filas, list):
        raise ValueError("Formato de respuesta inesperado")
    if total != len(filas):
        raise ValueError(f"Respuesta incompleta: {len(filas)} de {total} registros")
    campos = ("nombre", "institution", "puesto", "sueldoBruto", "sueldoNeto")
    detalles = []
    for fila in filas:
        if not isinstance(fila, dict) or any(c not in fila for c in campos):
            raise ValueError("Registro incompleto")
        for c in campos[:3]:
            if not isinstance(fila[c], str):
                raise ValueError("Campo de texto no válido")
        for c in campos[3:]:
            v = fila[c]
            if v is not None and (type(v) not in (int, float) or not math.isfinite(v)):
                raise ValueError("Remuneración no válida")
        detalles.append({c: fila[c] for c in campos})
    return total, detalles


def es_respuesta(response, nombre):
    try:
        datos = response.request.post_data_json
        return (response.url.rstrip("/") == API.rstrip("/")
                and response.request.method == "POST"
                and datos.get("operationName") == "consultaNombre"
                and datos.get("variables", {}).get("nombre") == nombre)
    except Exception:
        return False


def clic_opcional(locator, timeout=1500):
    from playwright.sync_api import TimeoutError
    try:
        locator.wait_for(state="visible", timeout=timeout)
        locator.click(timeout=timeout)
        return True
    except TimeoutError:
        return False


def abrir_pagina(contexto):
    pagina = contexto.new_page()
    try:
        pagina.goto(URL, wait_until="domcontentloaded", timeout=60000)
        clic_opcional(pagina.locator("a.fadeIn2").filter(has_text="Continuar al sitio"), 15000)
        clic_opcional(pagina.locator("#modal-apf a.modal-close").filter(has_text="Aceptar"), 15000)
        pagina.locator("#apfName").wait_for(state="visible", timeout=60000)
        return pagina
    except Exception:
        pagina.close()
        raise


def consultar(pagina, nombre):
    # Garantiza el criterio normalizado incluso si se invoca fuera de la interfaz.
    nombre = normalizar(nombre)
    if len(nombre.split()) < 2:
        raise ValueError("Ingresa al menos dos palabras.")
    campo = pagina.locator("#apfName")
    campo.fill(nombre, timeout=15000)
    buscar = pagina.locator("a.btn.btn-custom:visible").filter(has_text="Buscar")
    with pagina.expect_response(lambda r: es_respuesta(r, nombre), timeout=30000) as evento:
        buscar.click(timeout=15000)
    respuesta = evento.value
    if respuesta.status != 200:
        raise ValueError(f"HTTP {respuesta.status}")
    total, detalles = analizar_respuesta(respuesta.json())
    pagina.wait_for_timeout(1500)
    clic_opcional(pagina.locator(".swal2-confirm:visible"))
    return total, detalles


def ejecutar_lote(nombres, cancelar, avisos, visible=False):
    """Se ejecuta exclusivamente en el hilo de Nómina; Tk recibe mensajes por cola."""
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as pw:
            canales = (None, "chrome", "msedge") if getattr(sys, "frozen", False) else ("chrome", "msedge", None)
            browser = None
            for canal in canales:
                try:
                    browser = pw.chromium.launch(channel=canal, headless=not visible)
                    break
                except Exception:
                    continue
            if browser is None:
                raise RuntimeError("No se pudo abrir Chrome, Edge o Chromium integrado.")
            try:
                contexto = browser.new_context(locale="es-MX", viewport={"width": 1300, "height": 850})
                pagina = None
                try:
                    for indice, nombre in nombres:
                        if cancelar.is_set():
                            break
                        nombre = normalizar(nombre)
                        avisos.put(("trabajando", indice))
                        resultado = Resultado(nombre, fecha=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                        try:
                            if len(nombre.split()) < 2:
                                raise ValueError("Ingresa al menos dos palabras.")
                            if pagina is None:
                                pagina = abrir_pagina(contexto)
                            resultado.total, resultado.detalles = consultar(pagina, nombre)
                            resultado.estado = "ENCONTRADO" if resultado.total else "SIN RESULTADOS"
                        except Exception as exc:
                            resultado.estado = "ERROR"
                            resultado.observacion = str(exc).splitlines()[0][:300]
                            if pagina is not None:
                                try:
                                    pagina.close()
                                except Exception:
                                    pass
                                pagina = None
                        avisos.put(("fila", (indice, resultado)))
                        if cancelar.wait(0.8):
                            break
                finally:
                    contexto.close()
            finally:
                browser.close()
    except Exception as exc:
        avisos.put(("error", str(exc).splitlines()[0][:300]))
    finally:
        avisos.put(("fin", None))


def agregar_hoja_nomina(wb, resultados):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    ws = wb.create_sheet("Nómina APF")
    ws.append(["Nombre consultado", "Resultado", "Coincidencias", "Nombre encontrado",
               "Institución", "Puesto", "Sueldo bruto mensual", "Sueldo neto estimado",
               "Fecha de consulta", "Observación", "Fuente"])
    for r in resultados:
        for d in r.detalles or [{}]:
            ws.append([r.consulta, r.estado, r.total, d.get("nombre"),
                       d.get("institution"), d.get("puesto"), d.get("sueldoBruto"),
                       d.get("sueldoNeto"), r.fecha, r.observacion, URL])
            # Los textos externos nunca deben interpretarse como fórmulas.
            for celda in ws[ws.max_row]:
                if isinstance(celda.value, str):
                    celda.data_type = "s"
            for col in (7, 8):
                ws.cell(ws.max_row, col).number_format = '"$"#,##0.00'
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for celda in ws[1]:
        celda.fill = PatternFill("solid", fgColor="17324D")
        celda.font = Font(color="FFFFFF", bold=True)
        celda.alignment = Alignment(wrap_text=True)
    for i, ancho in enumerate([38, 22, 16, 38, 55, 65, 24, 24, 23, 50, 60], 1):
        ws.column_dimensions[get_column_letter(i)].width = ancho
    return ws


def exportar_nomina(resultados, destino, siger=None):
    from openpyxl import Workbook, load_workbook
    from tempfile import TemporaryDirectory
    from core import exportar_excel
    if siger:
        with TemporaryDirectory() as tmp:
            temporal = str(Path(tmp) / "siger.xlsx")
            exportar_excel(siger, temporal)
            wb = load_workbook(temporal)
    else:
        wb = Workbook()
        wb.remove(wb.active)
    try:
        agregar_hoja_nomina(wb, resultados)
        wb.save(destino)
    finally:
        wb.close()

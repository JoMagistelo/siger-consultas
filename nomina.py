"""Nómina APF: consultas públicas mediante el formulario y captura de JSON.
No obtiene claves, cookies ni tokens; no reutiliza la sesión de SIGER.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import math
import sys
import time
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


# Un presupuesto de carga compartido evita sumar esperas independientes.
CARGA_TIMEOUT_MS = 45000
NAVEGACION_TIMEOUT_MS = 30000
RESPUESTA_TIMEOUT_MS = 30000
ACCION_TIMEOUT_MS = 8000
NAVEGADOR_TIMEOUT_MS = 15000


def es_solicitud(request, nombre):
    try:
        datos = request.post_data_json
        return (request.url.rstrip("/") == API.rstrip("/")
                and request.method == "POST"
                and datos.get("operationName") == "consultaNombre"
                and datos.get("variables", {}).get("nombre") == nombre)
    except Exception:
        return False


def es_respuesta(response, nombre):
    # Compatibilidad con el contrato original de correlación.
    try:
        datos = response.request.post_data_json
        return (response.url.rstrip("/") == API.rstrip("/")
                and response.request.method == "POST"
                and datos.get("operationName") == "consultaNombre"
                and datos.get("variables", {}).get("nombre") == nombre)
    except Exception:
        return False


def clic_opcional(locator, timeout=800):
    from playwright.sync_api import TimeoutError
    try:
        locator.click(timeout=timeout)
        return True
    except TimeoutError:
        return False


def abrir_pagina(contexto, fase=lambda texto: None):
    """Espera el formulario utilizable; procesa avisos solo cuando aparecen."""
    from playwright.sync_api import TimeoutError
    limite = time.monotonic() + CARGA_TIMEOUT_MS / 1000

    def restante():
        return max(0, int((limite - time.monotonic()) * 1000))

    pagina = contexto.new_page()
    try:
        fase("Cargando portal de Nómina APF…")
        pagina.goto(URL, wait_until="domcontentloaded",
                    timeout=max(1, min(NAVEGACION_TIMEOUT_MS, restante())))
        continuar = pagina.locator("a.fadeIn2").filter(has_text="Continuar al sitio")
        aceptar = pagina.locator("#modal-apf a.modal-close").filter(has_text="Aceptar")
        campo = pagina.locator("#apfName")
        fase("Esperando formulario de búsqueda…")
        while restante() > 0:
            # Una página puede cargar directamente el formulario, sin ambos avisos.
            # Revisar overlays primero, aunque el campo exista debajo de ellos.
            if continuar.is_visible():
                fase("Abriendo el sitio de Nómina…")
                clic_opcional(continuar, max(1, min(1000, restante())))
            elif aceptar.is_visible():
                fase("Cerrando aviso de Nómina…")
                clic_opcional(aceptar, max(1, min(1000, restante())))
            elif campo.is_visible():
                try:
                    # trial espera que sea accionable sin modificar el formulario.
                    campo.click(trial=True, timeout=max(1, min(400, restante())))
                    if campo.is_editable():
                        fase("Formulario de Nómina listo.")
                        return pagina
                except TimeoutError:
                    pass
            if restante() > 0:
                pagina.wait_for_timeout(min(200, restante()))
        raise TimeoutError("El formulario de Nómina APF no estuvo disponible en 45 segundos.")
    except Exception:
        try:
            pagina.close()
        except Exception:
            pass
        raise


def consultar(pagina, nombre, fase=lambda texto: None):
    # Conserva exactamente la normalización y el formulario público.
    nombre = normalizar(nombre)
    if len(nombre.split()) < 2:
        raise ValueError("Ingresa al menos dos palabras.")
    fase("Introduciendo criterio en el formulario…")
    aviso = pagina.locator(".swal2-confirm:visible")
    if aviso.is_visible():
        clic_opcional(aviso)
    campo = pagina.locator("#apfName")
    campo.fill(nombre, timeout=ACCION_TIMEOUT_MS)
    buscar = pagina.locator("a.btn.btn-custom:visible").filter(has_text="Buscar")
    fase("Esperando respuesta del servicio de Nómina (máx. 30 s)…")
    # requestfinished, a diferencia de response, confirma que llegó el cuerpo.
    # Mantener el mismo endpoint, operación GraphQL y nombre exacto.
    with pagina.expect_event("requestfinished", predicate=lambda r: es_solicitud(r, nombre),
                             timeout=RESPUESTA_TIMEOUT_MS) as evento:
        buscar.click(timeout=ACCION_TIMEOUT_MS)
    respuesta = evento.value.response()
    if respuesta is None or not es_respuesta(respuesta, nombre):
        raise ValueError("No se recibió una respuesta de Nómina correlacionada con el criterio.")
    if respuesta.status != 200:
        raise ValueError(f"HTTP {respuesta.status}")
    fase("Validando respuesta y coincidencias…")
    total, detalles = analizar_respuesta(respuesta.json())
    # El aviso es opcional: no penalizar cada búsqueda con una pausa fija.
    clic_opcional(pagina.locator(".swal2-confirm:visible"))
    return total, detalles


def ejecutar_lote(nombres, cancelar, avisos, visible=False):
    """Motor compartido por Flet y Tkinter; navegador independiente y eventos por cola."""
    from playwright.sync_api import sync_playwright

    etapa = "Inicializando Playwright"
    def fase(texto):
        nonlocal etapa
        if etapa != texto:
            etapa = texto
            avisos.put(("fase", texto))

    try:
        with sync_playwright() as pw:
            canales = (None, "chrome", "msedge") if getattr(sys, "frozen", False) else ("chrome", "msedge", None)
            browser = None
            for canal in canales:
                if cancelar.is_set():
                    return
                fase(f"Abriendo {canal or 'Chromium'}…")
                try:
                    browser = pw.chromium.launch(channel=canal, headless=not visible,
                                                 timeout=NAVEGADOR_TIMEOUT_MS)
                    break
                except Exception:
                    continue
            if browser is None:
                raise RuntimeError("No se pudo abrir Chrome, Edge o Chromium integrado.")
            try:
                fase("Preparando contexto de navegación…")
                contexto = browser.new_context(locale="es-MX", viewport={"width": 1300, "height": 850})
                pagina = None
                try:
                    for indice, nombre in nombres:
                        if cancelar.is_set():
                            break
                        nombre = normalizar(nombre)
                        avisos.put(("trabajando", indice))
                        resultado = Resultado(nombre, fecha=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                        fallo_carga = False
                        try:
                            if len(nombre.split()) < 2:
                                fase("Validando criterio de búsqueda…")
                                raise ValueError("Ingresa al menos dos palabras.")
                            if pagina is None:
                                try:
                                    pagina = abrir_pagina(contexto, fase)
                                except Exception:
                                    fallo_carga = True
                                    raise
                            if cancelar.is_set():
                                # La consulta aún no fue enviada; conservar el pendiente.
                                break
                            resultado.total, resultado.detalles = consultar(pagina, nombre, fase)
                            resultado.estado = "ENCONTRADO" if resultado.total else "SIN RESULTADOS"
                        except Exception as exc:
                            resultado.estado = "ERROR"
                            resultado.observacion = f"{etapa}: {str(exc).splitlines()[0]}"[:300]
                            if pagina is not None:
                                try:
                                    pagina.close()
                                except Exception:
                                    pass
                                pagina = None
                        avisos.put(("fila", (indice, resultado)))
                        if fallo_carga:
                            # No repetir el mismo arranque fallido por cada nombre.
                            avisos.put(("error", "No se pudo preparar el portal. Las consultas restantes quedan pendientes."))
                            break
                        if cancelar.wait(0.8):
                            break
                finally:
                    contexto.close()
            finally:
                browser.close()
    except Exception as exc:
        avisos.put(("error", f"{etapa}: {str(exc).splitlines()[0]}"[:300]))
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

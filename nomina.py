"""Nómina APF: consultas públicas mediante el formulario y captura de JSON.
No obtiene claves, cookies ni tokens; no reutiliza la sesión de SIGER.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import math
from builtins import TimeoutError as LimiteAviso
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

URL = "https://nominatransparente.rhnet.gob.mx/nomina-APF"
PORTAL_HOME = "https://nominatransparente.rhnet.gob.mx/"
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
NAVEGACION_TIMEOUT_MS = 20000
RUTA_DIRECTA_TIMEOUT_MS = 25000
RESPUESTA_TIMEOUT_MS = 30000
ACCION_TIMEOUT_MS = 8000
NAVEGADOR_TIMEOUT_MS = 15000
AVISO_REINTENTO_S = 1.5
AVISO_MAX_INTENTOS = 4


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


@dataclass
class AvanceAviso:
    """Un clic despachado no confirma que desapareció la pantalla."""
    intentos: int = 0
    siguiente: float = 0.0

    def intentar(self, locator, etiqueta, fase, timeout):
        ahora = time.monotonic()
        if ahora < self.siguiente:
            return
        if self.intentos >= AVISO_MAX_INTENTOS:
            raise LimiteAviso(f"{etiqueta}: sigue visible tras {self.intentos} intentos.")
        self.intentos += 1
        fase(f"{etiqueta} (intento {self.intentos}/{AVISO_MAX_INTENTOS})…")
        # Incluso si Playwright confirma el clic, se exige que el portal avance.
        # No usar force=True ni JavaScript para saltarse los controles.
        clic_opcional(locator, timeout)
        self.siguiente = time.monotonic() + AVISO_REINTENTO_S


def campo_busqueda(pagina):
    """Preferir el identificador validado; alternativa por nombre accesible explícito."""
    campo = pagina.locator("#apfName")
    if campo.count() == 1 and campo.is_visible():
        return campo
    # No elegir un input genérico ni enviar el nombre a un campo ambiguo.
    alternativas = (
        pagina.get_by_role("textbox", name="Nombre del Servidor Público", exact=True),
        pagina.get_by_placeholder("Nombre del Servidor Público", exact=True),
    )
    for candidato in alternativas:
        if candidato.count() == 1 and candidato.is_visible():
            return candidato
    return None


def ubicacion_segura(pagina):
    """Diagnóstico sin query strings, fragmentos, HTML, cookies ni nombres."""
    try:
        url = urlsplit(pagina.url)
        return f"{url.scheme}://{url.hostname or '?'}{url.path}" if url.hostname else url.scheme or "desconocida"
    except (TypeError, ValueError):
        return "desconocida"


def abrir_pagina(contexto, fase=lambda texto: None, cancelar=None):
    """Ruta conocida primero; alternativa por el inicio oficial si no aparece el formulario."""
    from playwright.sync_api import Error, TimeoutError
    limite = time.monotonic() + CARGA_TIMEOUT_MS / 1000
    directo = min(limite, time.monotonic() + RUTA_DIRECTA_TIMEOUT_MS / 1000)

    def restante(hasta):
        return max(0, int((hasta - time.monotonic()) * 1000))

    def detenido():
        return cancelar is not None and cancelar.is_set()

    pagina = contexto.new_page()
    ultimo_http = None
    ultimo_error = None
    try:
        for ruta, hasta in ((URL, directo), (PORTAL_HOME, limite)):
            if detenido():
                raise InterruptedError("Carga cancelada antes de enviar una consulta.")
            if restante(hasta) <= 0:
                continue
            fase("Cargando portal de Nómina APF…" if ruta == URL else
                 "Probando entrada por la página inicial de Nómina…")
            try:
                # commit permite detectar el formulario sin esperar recursos de terceros.
                respuesta = pagina.goto(ruta, wait_until="commit",
                                        timeout=max(1, min(NAVEGACION_TIMEOUT_MS, restante(hasta))))
                ultimo_http = respuesta.status if respuesta else None
                if ultimo_http is not None and ultimo_http >= 400:
                    fase(f"El portal respondió HTTP {ultimo_http}.")
                    continue
            except Error as exc:
                ultimo_http = None
                # Conservar categoría de error, sin relajar TLS ni políticas del navegador.
                ultimo_error = str(exc).splitlines()[0].split(" at https://")[0][:180]
                fase("La navegación no pudo completarse.")
                continue
            continuar = pagina.locator("a.fadeIn2").filter(has_text="Continuar al sitio")
            aceptar = pagina.locator("#modal-apf a.modal-close").filter(has_text="Aceptar")
            enlace_apf = pagina.get_by_role("link", name="Nómina APF", exact=True)
            bienvenida = AvanceAviso()
            aviso = AvanceAviso()
            entrada_apf = AvanceAviso()
            fase("Esperando formulario de búsqueda…")
            while restante(hasta) > 0:
                if detenido():
                    raise InterruptedError("Carga cancelada antes de enviar una consulta.")
                # Nunca entrar criterios en un dominio distinto al portal autorizado.
                if urlsplit(pagina.url).hostname != urlsplit(URL).hostname:
                    fase("El portal redirigió fuera del dominio esperado.")
                    break
                try:
                    if continuar.is_visible():
                        bienvenida.intentar(continuar, "Abriendo el sitio de Nómina", fase,
                                            max(1, min(1000, restante(hasta))))
                    elif aceptar.is_visible():
                        aviso.intentar(aceptar, "Cerrando aviso de Nómina", fase,
                                       max(1, min(1000, restante(hasta))))
                    else:
                        campo = campo_busqueda(pagina)
                        if campo is not None:
                            campo.click(trial=True, timeout=max(1, min(400, restante(hasta))))
                            if campo.is_editable(timeout=max(1, min(400, restante(hasta)))):
                                fase("Formulario de Nómina listo.")
                                return pagina
                        elif enlace_apf.count() == 1 and enlace_apf.is_visible():
                            entrada_apf.intentar(enlace_apf, "Entrando a Nómina APF desde su navegación", fase,
                                                 max(1, min(1000, restante(hasta))))
                except LimiteAviso as exc:
                    ultimo_error = str(exc)
                    fase(ultimo_error)
                    break
                except TimeoutError:
                    pass
                if restante(hasta) > 0:
                    pagina.wait_for_timeout(max(1, min(200, restante(hasta))))
        raise TimeoutError("Formulario de Nómina APF no disponible. "
                           f"Última navegación: HTTP {ultimo_http or 'sin respuesta'}; "
                           f"ubicación: {ubicacion_segura(pagina)}. "
                           f"{ultimo_error or ''}")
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
    if urlsplit(pagina.url).hostname != urlsplit(URL).hostname:
        raise ValueError("El formulario está fuera del dominio esperado.")
    fase("Introduciendo criterio en el formulario…")
    aviso = pagina.locator(".swal2-confirm:visible")
    if aviso.is_visible():
        clic_opcional(aviso)
    campo = campo_busqueda(pagina)
    if campo is None:
        raise ValueError("El formulario de búsqueda ya no está disponible.")
    campo.fill(nombre, timeout=ACCION_TIMEOUT_MS)
    buscar = pagina.locator("a.btn.btn-custom:visible").filter(has_text="Buscar")
    if buscar.count() == 0:
        buscar = pagina.get_by_role("button", name="Buscar", exact=True)
    if buscar.count() != 1:
        raise ValueError("No se encontró un botón Buscar único en el formulario.")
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
                                    pagina = abrir_pagina(contexto, fase, cancelar)
                                except Exception:
                                    fallo_carga = True
                                    raise
                            if cancelar.is_set():
                                # La consulta aún no fue enviada; conservar el pendiente.
                                break
                            resultado.total, resultado.detalles = consultar(pagina, nombre, fase)
                            resultado.estado = "ENCONTRADO" if resultado.total else "SIN RESULTADOS"
                        except InterruptedError:
                            if cancelar.is_set():
                                break
                            raise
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

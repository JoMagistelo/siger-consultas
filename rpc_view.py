"""Modal Flet de coincidencias, ficha y socios del RPC (datos en memoria de sesión)."""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from functools import partial
from pathlib import Path
from uuid import uuid4

import flet as ft

import dgec_ui as ui
from rpc_detalles import normal, clave_empresa

EMP_COLS = [("FME", 90), ("Nombre / Razón social", 340), ("Oficina registral", 150), ("Socios / disponibilidad", 155)]
SOC_PAGE_SIZE = 100
SOC_COLS = [("Nombre(s)", 130), ("Paterno", 115), ("Materno", 115),
            ("RFC", 130), ("Estatus", 90), ("Nacionalidad", 95)]


def copiar_png_windows(archivo):
    """Copiar una imagen (no la ruta) al portapapeles nativo de Windows."""
    if os.name != "nt":
        raise OSError("El portapapeles de imágenes requiere Windows.")
    archivo = Path(archivo).resolve(strict=True)
    env = dict(os.environ, SIGER_EVIDENCIA_PNG=str(archivo))
    # La ruta viaja por entorno, nunca se interpola dentro del código PowerShell.
    script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$imagen = [System.Drawing.Image]::FromFile($env:SIGER_EVIDENCIA_PNG)
try {
    $bitmap = [System.Drawing.Bitmap]::new($imagen)
    try {
        $data = [System.Windows.Forms.DataObject]::new()
        $data.SetImage($bitmap)
        [System.Windows.Forms.Clipboard]::SetDataObject($data, $true, 5, 150)
    } finally { $bitmap.Dispose() }
} finally { $imagen.Dispose() }
"""
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-Command", script],
                   env=env, check=True, timeout=20, capture_output=True,
                   creationflags=subprocess.CREATE_NO_WINDOW)


def guardar_png_original(origen, destino):
    """Exportar exactamente los bytes de la evidencia original."""
    origen, destino = Path(origen), Path(destino)
    if origen.resolve() != destino.resolve():
        shutil.copyfile(origen, destino)


class RpcView:
    def __init__(self, panel):
        self.panel = panel
        self.page = panel.page
        self.dialog = None
        self.pending = None
        self.criterios = {}
        self.key = ()
        self.registro = None
        self.lista = None
        self.empresa = None
        self.ficha = None
        self.cache = {}
        self.errores_precarga = {}
        self.fichas = {}
        self.evidence_index = 0
        self.socios_offset = 0
        self.view = "empresas"
        self.cambio_local = False

    @property
    def busy(self):
        return self.pending is not None

    def open(self, record):
        if self.busy:
            return
        self.cambio_local = False
        self.registro = record
        self.criterios = record.criterios().copy()
        self.key = tuple(self.criterios.items())
        self.lista = self.cache.get(self.key)
        self.empresa = self.ficha = None
        ancho = self.page.width
        alto = self.page.height
        ancho = ancho if isinstance(ancho, (float, int)) and ancho > 0 else 1000
        alto = alto if isinstance(alto, (float, int)) and alto > 0 else 700
        self.modal_width = min(950, max(320, ancho - 110))
        self.modal_height = min(620, max(220, alto - 180))
        self.body = ft.Column([], width=self.modal_width, height=self.modal_height, spacing=7)
        self.dialog = ft.AlertDialog(modal=True,
                                     title=ft.Text("Detalles del registro", size=15, weight=ft.FontWeight.BOLD),
                                     content=self.body, actions=[])
        self.render("empresas")
        self.page.show_dialog(self.dialog)
        # Abrir siempre desde memoria. No enviar una búsqueda al hacer doble clic.

    def precargar(self, criterios, detalle=None, error=None):
        key = tuple(criterios.items())
        self.cache.pop(key, None)
        self.errores_precarga.pop(key, None)
        if self.dialog is not None and self.key == key:
            self.cambio_local = True
        for ficha in list(self.fichas):
            if ficha[0] == key:
                self.fichas.pop(ficha)
        if detalle is not None:
            self.cache[key] = detalle
        elif error:
            self.errores_precarga[key] = error

    @staticmethod
    def etiqueta(ficha):
        if ficha is None:
            return "Pendiente"
        estado = ficha.get("estado")
        socios = ficha.get("socios_estado")
        n = len(ficha.get("socios", []))
        if estado == "RESTRINGIDA" or socios == "RESTRINGIDA":
            return "Restringida"
        if estado == "ERROR" or socios == "ERROR":
            return "Error de lectura"
        if socios == "COMPLETA":
            return f"{n} socios" if n else "Sin socios registrados"
        if socios == "NO DISPONIBLE":
            return "Socios no disponibles"
        if socios == "CARGANDO":
            return f"{n} recuperados…" if n else "Recuperando socios…"
        return f"{n} parciales" if n else "Lectura incompleta"

    def resumen(self, record):
        key = tuple(record.criterios().items())
        lista = self.cache.get(key)
        if lista is None:
            return ("Bajo demanda" if (record.registros or 0) >= 10 else "Solo conteo") if record.estado == "ENCONTRADO" else "—"
        total = lista["total"]
        if not total:
            return "Sin coincidencias"
        fichas = [self.fichas.get((key, clave_empresa(e))) for e in lista["empresas"]]
        resueltas = sum(f is not None and
                        (f.get("estado") == "RESTRINGIDA" or f.get("socios_estado") in
                         ("COMPLETA", "RESTRINGIDA", "NO DISPONIBLE")) for f in fichas)
        return f"{resueltas}/{total} fichas" if any(f is not None for f in fichas) else "Empresas disponibles"

    def guardar_ficha(self, criterios, empresa, detalle):
        key = tuple(criterios.items())
        if key not in self.cache:
            return
        self.fichas[(key, clave_empresa(empresa))] = detalle
        if self.dialog is not None and key == self.key:
            self.cambio_local = True

    def fin_lote(self):
        if self.dialog is not None:
            self.cambio_local = True

    def actualizar_abierto(self):
        """Actualizar solo el modal local afectado, sin tocar el navegador."""
        if not self.cambio_local:
            return
        self.cambio_local = False
        if self.dialog is None or self.busy:
            return
        self.lista = self.cache.get(self.key)
        if self.view == "empresas":
            self.render("empresas")
        elif self.empresa is not None and self.view in ("ficha", "socios", "pendiente"):
            ficha = self.fichas.get((self.key, clave_empresa(self.empresa)))
            if ficha is not None:
                self.ficha = ficha
                self.render("socios" if self.view == "socios" else "ficha")
            elif self.view == "pendiente":
                self.render("pendiente")

    async def close(self, e):
        if self.busy:
            self.panel.motor.cancelar.set()
            self.render("espera", "Cancelando al terminar la operación en curso…")
            return
        self.page.pop_dialog()
        self.dialog = None
        self.cambio_local = False

    def request(self, accion, empresa=None, pendientes=None):
        if self.busy or self.panel.running:
            return
        if not self.panel.connected:
            self.render("error", "Conecta Chrome para recuperar información que aún no está disponible localmente.")
            return
        if not self.panel.motor.is_alive():
            self.render("error", "El motor de Chrome no está disponible. Reinicia la aplicación.")
            return
        self.panel.motor.cancelar.clear()
        self.pending = uuid4().hex
        if accion == "rpc_revisar":
            self.ficha = None
        datos = {"solicitud": self.pending, "criterios": self.criterios.copy()}
        if empresa is not None:
            datos["empresa"] = dict(empresa)
        if pendientes is not None:
            datos["pendientes"] = pendientes
        self.panel.comandos.put((accion, datos))
        self.render("espera", "Preparando navegación en el RPC…")

    async def descargar_fichas(self, e):
        if self.busy or self.panel.running or not self.panel.connected or not self.lista:
            return
        def pendiente(empresa):
            ficha = self.fichas.get((self.key, clave_empresa(empresa))) or {}
            return ficha.get("estado") != "RESTRINGIDA" and ficha.get("socios_estado") not in (
                "COMPLETA", "RESTRINGIDA", "NO DISPONIBLE")
        pendientes = [clave_empresa(empresa) for empresa in self.lista["empresas"] if pendiente(empresa)]
        if not pendientes:
            ui.notice(self.page, "RPC", "Todas las fichas disponibles ya fueron recuperadas.")
            return
        self.empresa = self.ficha = None
        self.request("rpc_fichas_manual", pendientes=pendientes)

    async def update_list(self, e):
        if self.busy or self.panel.running or not self.panel.connected:
            return
        self.cache.pop(self.key, None)
        for key in list(self.fichas):
            if key[0] == self.key:
                self.fichas.pop(key)
        self.lista = self.empresa = self.ficha = None
        self.request("rpc_listar")

    def event(self, kind, data):
        if data.get("solicitud") != self.pending or not self.dialog:
            return
        if kind == "rpc_fase":
            if self.view not in ("ficha", "socios"):
                self.render("espera", data["texto"])
            return
        if kind == "rpc_parcial":
            self.ficha = data["detalle"]
            self.fichas[(self.key, clave_empresa(self.empresa))] = self.ficha
            self.render("socios" if self.view == "socios" else "ficha")
            return
        self.pending = None
        if kind == "rpc_error":
            if self.ficha is not None and self.empresa is not None:
                self.ficha = dict(self.ficha, socios_estado="INCOMPLETA", mensaje=data["texto"])
                self.fichas[(self.key, clave_empresa(self.empresa))] = self.ficha
                self.render("ficha")
            else:
                self.render("error", data["texto"])
        elif data["accion"] in ("rpc_listar", "rpc_fichas_manual"):
            self.lista = data["detalle"]
            self.cache[self.key] = self.lista
            self.empresa = self.ficha = None
            self.render("empresas")
        else:
            self.ficha = data["detalle"]
            self.fichas[(self.key, clave_empresa(self.empresa))] = self.ficha
            self.render("socios" if self.view == "socios" else "ficha")

    async def choose(self, empresa, e):
        self.empresa = empresa
        self.socios_offset = 0
        self.fill_empresas(self.search.value or "")
        self.review.disabled = False
        ficha = self.fichas.get((self.key, clave_empresa(empresa)))
        self.direct_socios.disabled = not (ficha and ficha.get("socios"))
        self.page.update()

    async def review_company(self, e):
        if self.empresa is None:
            return
        self.ficha = self.fichas.get((self.key, clave_empresa(self.empresa)))
        if self.ficha is not None:
            self.render("ficha")
        elif self.panel.running or not self.panel.connected:
            self.render("pendiente")
        else:
            self.request("rpc_revisar", self.empresa)

    async def retry_company(self, e):
        if self.empresa is not None and not self.panel.running and self.panel.connected:
            self.request("rpc_revisar", self.empresa)

    async def back(self, e):
        self.render("empresas")

    async def show_partners(self, e):
        self.socios_offset = 0
        self.render("socios")

    async def show_local_partners(self, e):
        if self.empresa is not None:
            ficha = self.fichas.get((self.key, clave_empresa(self.empresa)))
            if ficha and ficha.get("socios"):
                self.ficha = ficha
                self.socios_offset = 0
                self.render("socios")

    async def show_ficha(self, e):
        self.render("ficha")

    async def show_evidences(self, e):
        # Abrir la captura de la página de la empresa seleccionada, si existe.
        pagina = int(self.empresa.get("pagina", 1)) if self.empresa else 1
        self.evidence_index = max(0, min(len(self.lista["evidencias"]) - 1, pagina - 1))
        self.render("evidencias")

    async def move_evidence(self, delta, e):
        self.evidence_index = max(0, min(len(self.lista["evidencias"]) - 1, self.evidence_index + delta))
        self.render("evidencias")

    def evidencia_actual(self):
        return Path(self.lista["evidencias"][self.evidence_index])

    async def copy_evidence(self, e):
        archivo = self.evidencia_actual()
        try:
            await asyncio.to_thread(copiar_png_windows, archivo)
        except (OSError, subprocess.SubprocessError):
            ui.notice(self.page, "Evidencia", "No se pudo copiar la imagen. Puedes descargar el PNG original.")
        else:
            ui.notice(self.page, "Evidencia", "Imagen copiada. Puedes pegarla directamente en Word.")

    async def download_evidence(self, e):
        archivo = self.evidencia_actual()
        try:
            destino = await ft.FilePicker().save_file(
                dialog_title="Guardar evidencia original",
                file_name=f"RPC_evidencia_{self.evidence_index + 1:03d}.png",
                file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["png"])
            if not destino:
                return
            if not destino.lower().endswith(".png"):
                destino += ".png"
            await asyncio.to_thread(guardar_png_original, archivo, destino)
        except (OSError, RuntimeError, ValueError):
            ui.notice(self.page, "Evidencia", "No se pudo guardar el PNG original.")
        else:
            ui.notice(self.page, "Evidencia", "PNG original guardado correctamente.")

    async def open_evidence(self, e):
        try:
            archivo = Path(self.lista["evidencias"][self.evidence_index])
            if not archivo.is_file():
                raise OSError("Archivo ausente")
            os.startfile(str(archivo))
        except (OSError, AttributeError):
            ui.notice(self.page, "Evidencia local", "No se pudo abrir el PNG original en el visor del sistema.")

    async def search_empresas(self, e):
        self.fill_empresas(self.search.value or "")
        self.page.update()

    @classmethod
    def celda_disponibilidad(cls, ficha):
        texto = cls.etiqueta(ficha)
        restringida = texto == "Restringida"
        color = "#956521" if restringida else ui.GREEN_DARK if ficha and ficha.get("socios_estado") == "COMPLETA" else ui.DANGER if texto == "Error de lectura" else None
        celda = ui.cell(texto, 155, color=color)
        if restringida:
            celda.content.weight = ft.FontWeight.BOLD
        return celda

    def fill_empresas(self, query):
        needle = normal(query)
        items = []
        for empresa in self.lista["empresas"]:
            if needle and needle not in normal(" ".join(str(empresa[k]) for k in ("fme", "razon", "oficina"))):
                continue
            selected = self.empresa is empresa
            ficha = self.fichas.get((self.key, clave_empresa(empresa)))
            items.append(ft.Container(
                ft.Row([ui.cell(empresa["fme"], 90), ui.cell(empresa["razon"], 340),
                        ui.cell(empresa["oficina"], 150), self.celda_disponibilidad(ficha)], spacing=0),
                bgcolor=ui.GREEN_LIGHT if selected else ui.CREAM if len(items) % 2 else ui.WHITE,
                border=ft.Border.all(1, ui.GREEN) if selected else None,
                on_click=partial(self.choose, empresa), padding=2, border_radius=4))
        self.rows.controls = items or [ft.Text("Sin coincidencias para mostrar.", size=11)]

    async def search_socios(self, e):
        self.socios_offset = 0
        self.fill_socios(self.search.value or "")
        self.page.update()

    async def move_socios(self, delta, e):
        self.socios_offset = max(0, self.socios_offset + delta * SOC_PAGE_SIZE)
        self.fill_socios(self.search.value or "")
        self.page.update()

    def fill_socios(self, query):
        needle = normal(query)
        campos = ("nombre", "paterno", "materno", "rfc", "estatus", "nacionalidad")
        socios = self.ficha.get("socios", [])
        filtrados = [s for s in socios if not needle or needle in normal(" ".join(s.get(k, "") for k in campos))]
        n = len(filtrados)
        self.socios_offset = min(self.socios_offset, ((n - 1) // SOC_PAGE_SIZE) * SOC_PAGE_SIZE if n else 0)
        fin = min(n, self.socios_offset + SOC_PAGE_SIZE)
        items = []
        for socio in filtrados[self.socios_offset:fin]:
            items.append(ft.Container(
                ft.Row([ui.cell(socio.get(k, "") or "—", width)
                        for k, (_, width) in zip(campos, SOC_COLS)], spacing=0),
                bgcolor=ui.CREAM if len(items) % 2 else ui.WHITE, padding=2,
                tooltip=" · ".join(f"{label}: {socio.get(key) or '—'}" for label, key in (
                    ("Serie", "serie"), ("Fecha de constitución", "fecha_constitucion"),
                    ("Acciones", "acciones"), ("Total", "total"), ("Valor", "valor")))))
        self.rows.controls = items or [ft.Text("Sin socios para mostrar con ese filtro.", size=11)]
        self.socios_count.value = f"{n} de {len(socios)} registros"
        if n > SOC_PAGE_SIZE:
            self.socios_count.value += f" · Mostrando {self.socios_offset + 1}–{fin}"
        if self.ficha.get("socios_estado") != "COMPLETA" and "socios_total" in self.ficha:
            self.socios_count.value += f" recuperados · {self.ficha['socios_total']} anunciados"
        self.socios_prev.disabled = self.socios_offset == 0
        self.socios_next.disabled = fin >= n

    def render(self, view, message=""):
        anterior = self.view
        filtro_anterior = (self.search.value or "") if anterior == view and view in ("socios", "empresas") and hasattr(self, "search") else ""
        self.view = view
        if self.dialog is None:
            return
        record = self.registro
        # Primer control conserva el criterio original del registro (también en las pruebas).
        content = [ft.Text(record.original, size=12, weight=ft.FontWeight.BOLD, selectable=True),
                   ft.Text(f"Resultado: {record.estado} · Registros: {record.registros if record.registros is not None else '—'}",
                           size=11), ft.Divider()]
        actions = [ui.button("Cancelar" if self.busy else "Cerrar", self.close)]
        if view == "espera":
            content.extend([ft.ProgressBar(color=ui.GREEN), ft.Text(message, size=12),
                            ft.Text("No manipules la pestaña de SIGER mientras se recuperan los datos.", size=10)])
        elif view == "error":
            content.append(ft.Text(message, size=12, color=ui.DANGER, selectable=True))
            if self.lista is not None:
                actions.insert(0, ft.OutlinedButton(content="Regresar a empresas", on_click=self.back))
            else:
                actions.insert(0, ft.OutlinedButton(content="Reintentar", on_click=self.update_list))
        elif view == "pendiente":
            content.extend([ft.Text(self.empresa["razon"], size=13, weight=ft.FontWeight.BOLD),
                            ft.Text("La ficha todavía no se ha recuperado. " + ("El lote continúa; podrás revisar los datos conforme lleguen." if self.panel.running else "Conecta Chrome para consultar esta ficha."), size=12)])
            actions.insert(0, ft.OutlinedButton(content="Regresar", on_click=self.back))
            if not self.panel.running and self.panel.connected:
                actions.insert(0, ui.button("Recuperar ficha", self.retry_company))
        elif view == "empresas":
            if record.estado == "CONSULTANDO" and self.lista is None:
                content.append(ft.Text("Consulta en curso; los resultados aparecerán cuando se recuperen.", size=11))
            elif record.estado != "ENCONTRADO":
                content.append(ft.Text("No hay coincidencias registrales disponibles para revisar.", size=11))
            elif self.lista is None:
                content.append(ft.Text(self.errores_precarga.get(self.key, "Solo se guardó el conteo. Recupera las empresas cuando necesites consultar sus fichas."), size=11))
                if not self.panel.running and self.panel.connected:
                    actions.insert(0, ui.button("Recuperar empresas", self.update_list))
            else:
                content.append(ft.Text(f"{self.lista['total']} coincidencias recuperadas · "
                                       f"{len(self.lista['evidencias'])} evidencias originales", size=12))
                if self.lista["total"] != record.registros:
                    content.append(ft.Text("El total del portal cambió respecto al lote inicial.", color=ui.GOLD, size=10))
                self.search = ft.TextField(value=filtro_anterior, hint_text="Filtrar por FME, empresa u oficina", text_size=11,
                                           on_change=self.search_empresas)
                self.rows = ft.ListView(expand=True, spacing=2)
                content.extend([self.search, ui.table_header(EMP_COLS), self.rows])
                self.fill_empresas(filtro_anterior)
                self.review = ft.OutlinedButton(content="Ver detalle de la empresa", on_click=self.review_company, disabled=self.empresa is None)
                ficha = self.fichas.get((self.key, clave_empresa(self.empresa))) if self.empresa else None
                self.direct_socios = ui.button("Ver socios", self.show_local_partners, disabled=not (ficha and ficha.get("socios")))
                actions = [ft.IconButton(icon=ft.Icons.REFRESH, tooltip="Actualizar coincidencias",
                                         on_click=self.update_list, disabled=self.panel.running or not self.panel.connected),
                           self.direct_socios, self.review,
                           ft.OutlinedButton(content="Descargar fichas", on_click=self.descargar_fichas,
                                             disabled=self.panel.running or not self.panel.connected),
                           ft.OutlinedButton(content="Ver evidencia", on_click=self.show_evidences,
                                             disabled=not self.lista["evidencias"]), *actions]
        elif view == "ficha":
            content.extend([ft.Text(self.empresa["razon"], size=14, weight=ft.FontWeight.BOLD, selectable=True),
                            ft.Text(f"FME {self.empresa['fme']} · {self.empresa['oficina']}", size=11)])
            if self.ficha["estado"] == "ERROR":
                content.append(ft.Text(self.ficha.get("mensaje", "No se recuperó la ficha."), size=12, color=ui.DANGER))
            elif self.ficha["estado"] == "RESTRINGIDA":
                content.append(ft.Container(ft.Text(self.ficha["mensaje"], size=12, color=ui.GREEN_DARK),
                                            bgcolor=ui.CREAM, padding=14, border_radius=6))
            else:
                fields = [ft.Container(ft.Column([ft.Text(k, size=10, color=ui.GREEN_DARK),
                                                   ft.Text(v or "No disponible", size=12, selectable=True)],
                                                  spacing=2), bgcolor=ui.CREAM, padding=8, border_radius=4)
                          for k, v in self.ficha["datos"].items()]
                content.extend([ft.Text(f"Socios: {self.ficha.get('socios_estado', 'NO DISPONIBLE')} · "
                                        f"{len(self.ficha.get('socios', []))}" + (f" de {self.ficha['socios_total']}" if "socios_total" in self.ficha else "") + " registros", size=11),
                                ft.ListView(controls=fields, expand=True, spacing=4)])
                if self.ficha.get("mensaje"):
                    content.append(ft.Text(self.ficha["mensaje"], size=10, color=ui.DANGER))
                actions.insert(0, ui.button("Ver socios", self.show_partners,
                                            disabled=not self.ficha.get("socios")))
            if self.ficha.get("socios_estado") in ("INCOMPLETA", "ERROR", "CARGANDO") and not self.panel.running and not self.busy and self.panel.connected:
                actions.insert(0, ft.OutlinedButton(content="Reintentar ficha", on_click=self.retry_company))
            if self.busy or (self.panel.running and self.ficha.get("socios_estado") == "CARGANDO"):
                content.append(ft.ProgressBar(color=ui.GREEN))
            if self.ficha.get("aviso_regreso"):
                content.append(ft.Text(self.ficha["aviso_regreso"], size=10, color=ui.DANGER))
            actions.insert(0, ft.OutlinedButton(content="Regresar", on_click=self.back, disabled=self.busy))
        elif view == "socios":
            content.extend([ft.Text(self.empresa["razon"], size=13, weight=ft.FontWeight.BOLD),
                            ft.Text("Coincidencias de nombres no acreditan identidad. RFC vacío = no disponible.",
                                    size=10)])
            metricas = self.ficha.get("metricas_socios")
            if metricas:
                content.append(ft.Text(f"Lectura: {metricas.get('AJAX_XML', 0)} páginas XML · {metricas.get('AJAX_DOM', 0)} AJAX/DOM · {metricas.get('DOM', 0)} DOM · {metricas['segundos']} s", size=10))
            if self.ficha.get("socios_estado") != "COMPLETA":
                content.append(ft.Text("Lectura " + self.ficha.get("socios_estado", "INCOMPLETA").lower() + ": los registros disponibles todavía no constituyen la tabla completa.", size=11, color=ui.DANGER))
            self.search = ft.TextField(value=filtro_anterior, hint_text="Filtrar por nombre, apellidos o RFC disponible", text_size=11,
                                       on_change=self.search_socios)
            self.rows = ft.ListView(expand=True, spacing=2)
            self.socios_count = ft.Text("", size=10, expand=True)
            self.socios_prev = ft.IconButton(icon=ft.Icons.CHEVRON_LEFT, on_click=partial(self.move_socios, -1))
            self.socios_next = ft.IconButton(icon=ft.Icons.CHEVRON_RIGHT, on_click=partial(self.move_socios, 1))
            content.extend([self.search, ft.Row([self.socios_count, self.socios_prev, self.socios_next]), ui.table_header(SOC_COLS), self.rows])
            self.fill_socios(filtro_anterior)
            actions.insert(0, ft.OutlinedButton(content="Ver detalle de la empresa", on_click=self.show_ficha))
            actions.insert(0, ft.OutlinedButton(content="Regresar a empresas", on_click=self.back, disabled=self.busy))
        elif view == "evidencias":
            evidencias = self.lista["evidencias"]
            idx = self.evidence_index
            content.append(ft.Text(f"Captura original del RPC · Página {idx+1} de {len(evidencias)}", size=12))
            try:
                archivo = Path(evidencias[idx])
                content.append(ft.Container(ft.Image(src=archivo.read_bytes(), fit=ft.BoxFit.CONTAIN,
                                                     width=self.modal_width - 20, height=max(100, self.modal_height - 155)),
                                            expand=True, alignment=ft.Alignment.CENTER, bgcolor=ui.WHITE,
                                            padding=8, border_radius=5))
                content.append(ft.Text("PNG original · vista proporcional. Ábrelo para ampliar.", size=10))
            except OSError:
                content.append(ft.Text("El archivo local de evidencia no está disponible.", color=ui.DANGER))
            actions = [ft.OutlinedButton(content="Regresar", on_click=self.back),
                       ft.IconButton(icon=ft.Icons.OPEN_IN_NEW, tooltip="Abrir PNG original", on_click=self.open_evidence),
                       ft.OutlinedButton(content="Copiar imagen", on_click=self.copy_evidence),
                       ui.button("Descargar PNG", self.download_evidence),
                       ft.IconButton(icon=ft.Icons.CHEVRON_LEFT, disabled=idx == 0,
                                     on_click=partial(self.move_evidence, -1)),
                       ft.IconButton(icon=ft.Icons.CHEVRON_RIGHT, disabled=idx+1 == len(evidencias),
                                     on_click=partial(self.move_evidence, 1)), *actions]
        self.body.controls = content
        self.dialog.actions = actions
        if getattr(self.dialog, "open", False):
            self.page.update()


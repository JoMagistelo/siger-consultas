"""Modal Flet de coincidencias, ficha y socios del RPC (datos en memoria de sesión)."""
from __future__ import annotations

from functools import partial
from pathlib import Path
from uuid import uuid4

import flet as ft

import dgec_ui as ui
from rpc_detalles import normal, clave_empresa

EMP_COLS = [("FME", 90), ("Nombre / Razón social", 410), ("Oficina registral", 180)]
SOC_COLS = [("Nombre(s)", 130), ("Paterno", 115), ("Materno", 115),
            ("RFC", 130), ("Estatus", 90), ("Nacionalidad", 95)]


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
        self.view = "empresas"

    @property
    def busy(self):
        return self.pending is not None

    def open(self, record):
        if self.busy:
            return
        self.registro = record
        self.criterios = record.criterios().copy()
        self.key = tuple(self.criterios.items())
        self.lista = self.cache.get(self.key)
        self.empresa = self.ficha = None
        self.body = ft.Column([], width=760, height=450, spacing=7)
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
        for ficha in list(self.fichas):
            if ficha[0] == key:
                self.fichas.pop(ficha)
        if detalle is not None:
            self.cache[key] = detalle
        elif error:
            self.errores_precarga[key] = error

    async def close(self, e):
        if self.busy:
            self.panel.motor.cancelar.set()
            self.render("espera", "Cancelando al terminar la operación en curso…")
            return
        self.page.pop_dialog()
        self.dialog = None

    def request(self, accion, empresa=None):
        if self.busy or self.panel.running:
            return
        if not self.panel.motor.is_alive():
            self.render("error", "El motor de Chrome no está disponible. Reinicia la aplicación.")
            return
        self.panel.motor.cancelar.clear()
        self.pending = uuid4().hex
        datos = {"solicitud": self.pending, "criterios": self.criterios.copy()}
        if empresa is not None:
            datos["empresa"] = dict(empresa)
        self.panel.comandos.put((accion, datos))
        self.render("espera", "Preparando navegación en el RPC…")

    async def update_list(self, e):
        if self.busy:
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
            self.render("socios" if self.view == "socios" else "ficha")
            return
        self.pending = None
        if kind == "rpc_error":
            self.render("error", data["texto"])
        elif data["accion"] == "rpc_listar":
            self.lista = data["detalle"]
            self.cache[self.key] = self.lista
            self.empresa = self.ficha = None
            self.render("empresas")
        else:
            self.ficha = data["detalle"]
            if (self.ficha["estado"] == "RESTRINGIDA" or
                self.ficha.get("socios_estado") in ("COMPLETA", "RESTRINGIDA", "NO DISPONIBLE")):
                self.fichas[(self.key, clave_empresa(self.empresa))] = self.ficha
            self.render("socios" if self.view == "socios" else "ficha")

    async def choose(self, empresa, e):
        self.empresa = empresa
        self.fill_empresas(self.search.value or "")
        self.review.disabled = self.panel.running
        self.page.update()

    async def review_company(self, e):
        if self.empresa is None:
            return
        self.ficha = self.fichas.get((self.key, clave_empresa(self.empresa)))
        if self.ficha is not None:
            self.render("ficha")
        else:
            self.request("rpc_revisar", self.empresa)

    async def back(self, e):
        self.render("empresas")

    async def show_partners(self, e):
        self.render("socios")

    async def show_ficha(self, e):
        self.render("ficha")

    async def show_evidences(self, e):
        self.evidence_index = 0
        self.render("evidencias")

    async def move_evidence(self, delta, e):
        self.evidence_index += delta
        self.render("evidencias")

    async def search_empresas(self, e):
        self.fill_empresas(self.search.value or "")
        self.page.update()

    def fill_empresas(self, query):
        needle = normal(query)
        items = []
        for empresa in self.lista["empresas"]:
            if needle and needle not in normal(" ".join(str(empresa[k]) for k in ("fme", "razon", "oficina"))):
                continue
            selected = self.empresa is empresa
            items.append(ft.Container(
                ft.Row([ui.cell(empresa["fme"], 90), ui.cell(empresa["razon"], 410),
                        ui.cell(empresa["oficina"], 180)], spacing=0),
                bgcolor=ui.GREEN_LIGHT if selected else ui.CREAM if len(items) % 2 else ui.WHITE,
                border=ft.Border.all(1, ui.GREEN) if selected else None,
                on_click=partial(self.choose, empresa), padding=2, border_radius=4))
        self.rows.controls = items or [ft.Text("Sin coincidencias para mostrar.", size=11)]

    async def search_socios(self, e):
        self.fill_socios(self.search.value or "")
        self.page.update()

    def fill_socios(self, query):
        needle = normal(query)
        items = []
        for socio in self.ficha.get("socios", []):
            campos = ("nombre", "paterno", "materno", "rfc", "estatus", "nacionalidad")
            if needle and needle not in normal(" ".join(socio.get(k, "") for k in campos)):
                continue
            items.append(ft.Container(
                ft.Row([ui.cell(socio.get(k, "") or "—", width)
                        for k, (_, width) in zip(campos, SOC_COLS)], spacing=0),
                bgcolor=ui.CREAM if len(items) % 2 else ui.WHITE, padding=2,
                tooltip=" · ".join(f"{label}: {socio.get(key) or '—'}" for label, key in (
                    ("Serie", "serie"), ("Fecha de constitución", "fecha_constitucion"),
                    ("Acciones", "acciones"), ("Total", "total"), ("Valor", "valor")))))
        self.rows.controls = items or [ft.Text("Sin socios para mostrar con ese filtro.", size=11)]
        self.socios_count.value = f"{len(items)} de {len(self.ficha.get('socios', []))} registros"
        if self.ficha.get("socios_estado") != "COMPLETA" and "socios_total" in self.ficha:
            self.socios_count.value += f" recuperados · {self.ficha['socios_total']} anunciados"

    def render(self, view, message=""):
        anterior = self.view
        filtro_anterior = (self.search.value or "") if anterior == view == "socios" and hasattr(self, "search") else ""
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
        elif view == "empresas":
            if record.estado != "ENCONTRADO":
                content.append(ft.Text("No hay coincidencias registrales disponibles para revisar.", size=11))
            elif self.lista is None:
                content.append(ft.Text(self.errores_precarga.get(self.key, "Este resultado solo tiene el conteo. Consulta con detalles para recuperar las empresas."), size=11))
                if not self.panel.running:
                    actions.insert(0, ui.button("Recuperar empresas", self.update_list))
            else:
                content.append(ft.Text(f"{self.lista['total']} coincidencias recuperadas · "
                                       f"{len(self.lista['evidencias'])} evidencias originales", size=12))
                if self.lista["total"] != record.registros:
                    content.append(ft.Text("El total del portal cambió respecto al lote inicial.", color=ui.GOLD, size=10))
                self.search = ft.TextField(hint_text="Filtrar por FME, empresa u oficina", text_size=11,
                                           on_change=self.search_empresas)
                self.rows = ft.ListView(expand=True, spacing=2)
                content.extend([self.search, ui.table_header(EMP_COLS), self.rows])
                self.fill_empresas("")
                self.review = ui.button("Revisar", self.review_company, disabled=self.empresa is None or self.panel.running)
                actions = [ft.OutlinedButton(content="Actualizar", on_click=self.update_list, disabled=self.panel.running),
                           ft.OutlinedButton(content="Evidencias", on_click=self.show_evidences,
                                             disabled=not self.lista["evidencias"]),
                           self.review, *actions]
        elif view == "ficha":
            content.extend([ft.Text(self.empresa["razon"], size=14, weight=ft.FontWeight.BOLD, selectable=True),
                            ft.Text(f"FME {self.empresa['fme']} · {self.empresa['oficina']}", size=11)])
            if self.ficha["estado"] == "RESTRINGIDA":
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
            if self.busy:
                content.append(ft.ProgressBar(color=ui.GREEN))
            if self.ficha.get("aviso_regreso"):
                content.append(ft.Text(self.ficha["aviso_regreso"], size=10, color=ui.DANGER))
            actions.insert(0, ft.OutlinedButton(content="Regresar", on_click=self.back, disabled=self.busy))
        elif view == "socios":
            content.extend([ft.Text(self.empresa["razon"], size=13, weight=ft.FontWeight.BOLD),
                            ft.Text("Coincidencias de nombres no acreditan identidad. RFC vacío = no disponible.",
                                    size=10)])
            if self.ficha.get("socios_estado") != "COMPLETA":
                content.append(ft.Text("Lectura " + self.ficha.get("socios_estado", "INCOMPLETA").lower() + ": los registros disponibles todavía no constituyen la tabla completa.", size=11, color=ui.DANGER))
            self.search = ft.TextField(value=filtro_anterior, hint_text="Filtrar por nombre, apellidos o RFC disponible", text_size=11,
                                       on_change=self.search_socios)
            self.rows = ft.ListView(expand=True, spacing=2)
            self.socios_count = ft.Text("", size=10)
            content.extend([self.search, self.socios_count, ui.table_header(SOC_COLS), self.rows])
            self.fill_socios(filtro_anterior)
            actions.insert(0, ft.OutlinedButton(content="Ficha registral", on_click=self.show_ficha))
        elif view == "evidencias":
            evidencias = self.lista["evidencias"]
            idx = self.evidence_index
            content.append(ft.Text(f"Captura original del RPC · Página {idx+1} de {len(evidencias)}", size=12))
            try:
                archivo = Path(evidencias[idx])
                content.append(ft.Image(src=archivo.read_bytes(), fit=ft.BoxFit.CONTAIN, expand=True))
                content.append(ft.Text(str(archivo), size=9, selectable=True))
            except OSError:
                content.append(ft.Text("El archivo local de evidencia no está disponible.", color=ui.DANGER))
            actions = [ft.OutlinedButton(content="Regresar", on_click=self.back),
                       ft.IconButton(icon=ft.Icons.CHEVRON_LEFT, disabled=idx == 0,
                                     on_click=partial(self.move_evidence, -1)),
                       ft.IconButton(icon=ft.Icons.CHEVRON_RIGHT, disabled=idx+1 == len(evidencias),
                                     on_click=partial(self.move_evidence, 1)), *actions]
        self.body.controls = content
        self.dialog.actions = actions
        if getattr(self.dialog, "open", False):
            self.page.update()

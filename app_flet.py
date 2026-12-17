"""Interfaz Flet DGEC. Los motores Playwright siguen en sus hilos originales."""
from __future__ import annotations

import asyncio
from functools import partial
from copy import deepcopy
from pathlib import Path
import queue
import threading
import time

import flet as ft

from core import Consulta, aplicar_edicion, exportar_excel, fecha_actual, preparar, reconciliar_entradas
from nomina import Resultado, ejecutar_lote, exportar_nomina, normalizar, preparar_nombres
import dgec_ui as ui
from rpc_view import RpcView
from cedula_ui import CedulaPanel
from windows_expediente_drop import WindowsExpedienteDropZone, DROP_HEIGHT_DIP, DROP_MARGIN_DIP, expediente_drop_paths
from cedula import plan_vinculos, vinculos_origen, texto

PAGE_SIZE = 80
FILTERS = (
    ("Consultas", None),
    ("Encontrados", ("ENCONTRADO",)),
    ("Sin resultados", ("SIN RESULTADOS",)),
    ("Errores / revisar", ("ERROR", "REVISAR")),
    ("Pendientes", ("PENDIENTE", "CONSULTANDO")),
)


def filtered_indices(records, selected):
    states = FILTERS[selected][1] if selected is not None else None
    return [i for i, record in enumerate(records) if states is None or record.estado in states]


def prepare_siger(text, tipo, previous):
    records = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            records.append(preparar(line.strip(), tipo))
        except ValueError as exc:
            records.append(Consulta(original=line.strip(), tipo=tipo, estado="REVISAR", observacion=str(exc)))
    return reconciliar_entradas(previous, records)


def pending_siger(records):
    return [(i, r) for i, r in enumerate(records)
            if r.estado not in ("REVISAR", "ENCONTRADO", "SIN RESULTADOS")]


def prepare_nomina(text, previous):
    by_name = {r.consulta: r for r in previous}
    return [by_name.get(n, Resultado(n)) for n in preparar_nombres(text)]


def elapsed(start, end=None):
    n = max(0, int((time.monotonic() if end is None else end) - start)) if start is not None else 0
    return f"{n // 60:02d}:{n % 60:02d}"


class Panel:
    """Controles, estado y paginación independientes por fuente."""
    def __init__(self, page, title, columns, *, is_siger):
        self.page = page
        self.is_siger = is_siger
        self.records = []
        self.running = False
        self.offset = 0
        self.active_filter = None
        self.selected = None
        self.started = None
        self.finished = None
        self.batch_total = self.batch_done = 0
        self.status = ft.Text("Listo.", size=10, color=ft.Colors.ON_SURFACE_VARIANT, expand=True)
        self.clock = ft.Text("00:00", size=11, weight=ft.FontWeight.BOLD)
        self.progress = ft.ProgressBar(value=0, color=ui.BURGUNDY, bgcolor=ui.BURGUNDY_LIGHT, bar_height=5)
        self.values = [ft.Text("0", size=19, weight=ft.FontWeight.BOLD, color=ui.GREEN_DARK)
                       for _ in range(5)]
        self.values[3].color = ui.DANGER
        self.input = ft.TextField(expand=True, multiline=True, min_lines=3, max_lines=4, text_size=11,
                                  hint_text="Pega un nombre, nombre y apellido o razón social por línea…" if is_siger
                                  else "Pega un nombre por línea…")
        self.import_button = ft.OutlinedButton(content="Importar Archivo", icon=ft.Icons.UPLOAD_FILE,
                                               disabled=True, tooltip="Reservado para el Excel de Estado de Cuenta Engine")
        self.stop = ft.OutlinedButton(content="Detener", icon=ft.Icons.STOP_CIRCLE, disabled=True)
        self.start = ui.button("Consultar lista", icon=ft.Icons.PLAY_ARROW)
        self.export = ui.button("Generar Excel", icon=ft.Icons.DOWNLOAD, gold=True, disabled=True)
        self.previous = ft.IconButton(icon=ft.Icons.CHEVRON_LEFT, on_click=self.prev_page, disabled=True)
        self.next = ft.IconButton(icon=ft.Icons.CHEVRON_RIGHT, on_click=self.next_page, disabled=True)
        self.range = ft.Text("0 consultas", size=10)
        self.body = ft.ListView(expand=True, spacing=1)
        table = ft.Column([ui.table_header(columns), self.body], expand=True, spacing=2)
        self.toolbar = ft.Column([self.import_button], spacing=8, width=255,
                                 horizontal_alignment=ft.CrossAxisAlignment.START)
        self.metric_cards = [ui.metric(label, value, partial(self.toggle_filter, i))
                             for i, ((label, _), value) in enumerate(zip(FILTERS, self.values))]
        self.filter_text = ft.Text("Todos los registros", size=10, color=ui.GREEN_DARK)
        self.actions = ft.Row([self.start, self.stop, self.export], spacing=6, wrap=True)
        self.title_row = ft.Row([ft.Text(title, size=13, weight=ft.FontWeight.BOLD), ft.Container(expand=True)],
                                spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self.control = ft.Column([
            self.title_row,
            ft.Container(ft.Row([self.input, self.toolbar], spacing=12, vertical_alignment=ft.CrossAxisAlignment.START),
                         padding=ft.Padding.only(top=8, bottom=4)),
            ft.Row(self.metric_cards, spacing=6),
            ft.Row([ft.Text("Resultados disponibles", size=12, weight=ft.FontWeight.BOLD),
                    self.filter_text, ft.Container(expand=True), self.previous, self.range, self.next], spacing=3),
            table, ft.Divider(height=7), self.actions,
            ft.Row([ft.Text("⏱", size=12), self.clock, self.status], spacing=6),
            self.progress,
        ], expand=True, spacing=4)

    def refresh(self, *, update=True):
        n = len(self.records)
        states = [r.estado for r in self.records]
        counts = (n, states.count("ENCONTRADO"), states.count("SIN RESULTADOS"),
                  states.count("ERROR") + states.count("REVISAR"),
                  states.count("PENDIENTE") + states.count("CONSULTANDO"))
        for value, count in zip(self.values, counts):
            value.value = str(count)
        for i, card in enumerate(self.metric_cards):
            ui.select_metric(card, i == self.active_filter)
        indices = filtered_indices(self.records, self.active_filter)
        count = len(indices)
        self.filter_text.value = ("Todos los registros" if self.active_filter is None
                                  else f"Filtro: {FILTERS[self.active_filter][0]} · pulsa de nuevo para quitar")
        self.offset = min(self.offset, ((count - 1) // PAGE_SIZE) * PAGE_SIZE if count else 0)
        self.body.controls = [self.make_row(i) for i in indices[self.offset:self.offset + PAGE_SIZE]]
        if not count:
            self.body.controls = [ft.Container(ft.Text("Sin registros para mostrar", size=11,
                                                       color=ft.Colors.ON_SURFACE_VARIANT),
                                               padding=14, alignment=ft.Alignment.CENTER)]
        self.range.value = (f"{self.offset + 1}–{min(count, self.offset + PAGE_SIZE)} de {count}"
                            if count else "0 registros")
        self.previous.disabled = self.offset == 0
        self.next.disabled = self.offset + PAGE_SIZE >= count
        self.export.disabled = not n or self.running
        self.export.bgcolor = "#E5E5E5" if self.export.disabled else ui.GOLD
        self.export.color = "#777777" if self.export.disabled else ui.BURGUNDY_DARK
        self.progress.value = self.batch_done / self.batch_total if self.batch_total else 0
        self.clock.value = elapsed(self.started, self.finished)
        if update:
            self.page.update()

    async def toggle_filter(self, i, e):
        self.active_filter = None if self.active_filter == i else i
        self.offset = 0
        self.selected = None
        if hasattr(self, "detail"):
            self.detail.disabled = True
        self.refresh()

    async def prev_page(self, e):
        self.offset = max(0, self.offset - PAGE_SIZE)
        self.refresh()

    async def next_page(self, e):
        if self.offset + PAGE_SIZE < len(filtered_indices(self.records, self.active_filter)):
            self.offset += PAGE_SIZE
        self.refresh()

    def begin(self, count):
        self.running = True
        self.batch_total, self.batch_done = count, 0
        self.last_error = None
        self.started, self.finished = time.monotonic(), None
        self.set_busy(True)

    def finish(self):
        self.running = False
        self.finished = time.monotonic()
        for r in self.records:
            if r.estado == "CONSULTANDO":
                r.estado = "PENDIENTE"
        self.set_busy(False)
        self.status.value = (f"Finalizado · {self.batch_done} de {self.batch_total} consultas · "
                             f"{sum(r.estado == 'ERROR' for r in self.records)} errores.")
        if self.last_error:
            self.status.value += " · " + self.last_error
        self.refresh(update=False)

    def set_busy(self, busy):
        self.input.disabled = busy
        self.start.disabled = busy
        self.start.bgcolor = "#E5E5E5" if busy else ui.BURGUNDY
        self.start.color = "#777777" if busy else ui.WHITE
        self.stop.disabled = not busy
        self.export.disabled = busy or not self.records

    async def save_path(self, filename):
        path = await ft.FilePicker().save_file(dialog_title="Guardar resultados Excel",
                                                file_name=filename, file_type=ft.FilePickerFileType.CUSTOM,
                                                allowed_extensions=["xlsx"])
        if path and not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        return path


class SigerPanel(Panel):
    columns = [("Entrada / Razón social", 260), ("Nombre(s)", 170), ("Paterno", 130),
               ("Materno", 130), ("Resultado", 130), ("Núm.", 60), ("Datos locales", 140), ("Editar", 52)]

    def __init__(self, page, worker_class):
        super().__init__(page, "Consulta de personas y sociedades", self.columns, is_siger=True)
        self.avisos, self.comandos = queue.Queue(), queue.Queue()
        self.motor = worker_class(self.avisos, self.comandos)
        self.connected = False
        self.rpc = RpcView(self)
        self.session = ft.Text("DESCONECTADA", size=11, weight=ft.FontWeight.BOLD,
                               color=ft.Colors.ON_SURFACE_VARIANT)
        self.session_light = ft.Container(width=13, height=13, bgcolor="#9CA3AF", border_radius=10,
                                          border=ft.Border.all(2, "#E5E7EB"))
        self.session_badge = ft.Container(ft.Row([self.session_light, self.session], spacing=6,
                                                 tight=True), padding=6, border_radius=8, bgcolor=ui.CREAM)
        self.connect = ui.button("Conectar Chrome", self.connect_browser, icon=ft.Icons.LANGUAGE)
        self.title_row.controls.extend([self.session_badge, self.connect])
        self.tipo = ft.Dropdown(width=124, dense=True, value="PERSONA", text_size=11,
                                content_padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                border_color="#C4CFC9", border_radius=7, filled=True, fill_color=ui.WHITE,
                                options=[ft.DropdownOption(key="PERSONA", text="Persona"), ft.DropdownOption(key="EMPRESA", text="Empresa")],
                                on_select=self.change_input)
        self.toolbar.width = 205
        self.toolbar.controls.insert(0, self.tipo)
        self.vinculos = ft.OutlinedButton(content="Usar vínculos de cédula", icon=ft.Icons.PEOPLE, on_click=self.copy_vinculos)
        self.toolbar.controls.append(self.vinculos)
        self.toolbar.controls.append(ft.Text("Doble clic: detalles · lápiz: editar", size=9,
                                              color=ft.Colors.ON_SURFACE_VARIANT))
        self.extraccion = ft.Dropdown(width=230, dense=True, text_size=11, value="9",
            content_padding=ft.Padding.symmetric(horizontal=9, vertical=3),
            border_color="#C4CFC9", border_radius=7, filled=True, fill_color=ui.WHITE,
            options=[ft.DropdownOption(key="9", text="Auto: menos de 10 empresas"),
                     *[ft.DropdownOption(key=str(n), text=f"Hasta {n} fichas") for n in (1, 5)],
                     ft.DropdownOption(key="0", text="Solo listado (menos de 10)")],
            tooltip="Desde 10 coincidencias, solo se guarda el conteo. Recupera el listado y las fichas a petición.")
        self.actions.controls.insert(1, self.extraccion)
        self.input.on_change = self.change_input
        self.start.on_click = self.start_serial
        self.stop.on_click = self.stop_batch
        self.export.on_click = self.save
        self.status.value = "Conecta Chrome y resuelve el CAPTCHA manualmente."
        self.motor.start()

    async def copy_vinculos(self, e):
        if self.running or self.rpc.busy:
            return
        panel = getattr(self, "cedula", None)
        if not panel or not panel.evaluation or panel.busy:
            ui.notice(self.page, "Vínculos", "Carga primero la evaluación socioeconómica.")
            return
        plan = plan_vinculos(panel.evaluation)
        origin = list(vinculos_origen(panel.evaluation))
        names = [texto(origin[indices[0]][0].get("Nombre")) for indices in plan.values()]
        if not names:
            ui.notice(self.page, "Vínculos", "No hay nombres válidos para consulta.")
            return
        # Sólo prepara el listado; no dispara consultas automáticamente.
        existentes = (self.input.value or "").splitlines() if self.tipo.value == "PERSONA" else []
        if self.tipo.value != "PERSONA" and (self.input.value or "").strip():
            ui.notice(self.page, "Vínculos", "Cambia a Persona o limpia el listado de empresas antes de importar.")
            return
        self.tipo.value = "PERSONA"
        seen = {normalizar(x) for x in existentes if x.strip()}
        for name in names:
            key = normalizar(name)
            if key not in seen:
                existentes.append(name)
                seen.add(key)
        self.input.value = "\n".join(existentes)
        self.prepare()
        self.refresh()

    async def connect_browser(self, e):
        self.comandos.put(("conectar", None))

    async def change_input(self, e):
        if not self.running:
            self.prepare()
            self.refresh()

    def prepare(self):
        if not self.running:
            self.records = prepare_siger(self.input.value or "", self.tipo.value or "PERSONA", self.records)
            self.selected = None

    def make_row(self, i):
        r = self.records[i]
        fields = ("original", "nombre", "paterno", "materno")
        controls = [ui.cell(getattr(r, field), width)
                    for field, (_, width) in zip(fields, self.columns)]
        controls += [ui.cell(r.estado, 130, color=ui.status_color(r.estado), tooltip=r.observacion or r.estado),
                     ui.cell(r.registros, 60), ui.cell(self.rpc.resumen(r), 140)]
        controls.append(ft.Container(ft.IconButton(icon=ft.Icons.EDIT_OUTLINED, icon_size=15,
                                                   tooltip="Editar criterios", disabled=self.running,
                                                   on_click=partial(self.edit, i)),
                                     expand=52, alignment=ft.Alignment.CENTER))
        row = ft.Container(ft.Row(controls, spacing=0), bgcolor=ui.status_background(r.estado, i), border_radius=3)
        return ft.GestureDetector(content=row, on_double_tap=partial(self.details, i))

    async def details(self, i, e):
        if 0 <= i < len(self.records):
            self.rpc.open(self.records[i])

    async def edit(self, i, e):
        if self.running or self.rpc.busy or not 0 <= i < len(self.records):
            return
        record = self.records[i]
        fields = [("original", "Entrada / razón social")]
        if record.tipo == "PERSONA":
            fields += [("nombre", "Nombre(s)"), ("paterno", "Apellido paterno"), ("materno", "Apellido materno")]
        selector = ft.Dropdown(value="original", label="Campo", text_size=11,
                               options=[ft.DropdownOption(key=k, text=label) for k, label in fields])
        text = ft.TextField(value=record.original, autofocus=True, text_size=12, label="Valor")
        async def change_field(e):
            text.value = getattr(record, selector.value)
            text.error_text = None
            self.page.update()
        selector.on_select = change_field
        async def save(e):
            if self.running or i >= len(self.records) or self.records[i] is not record:
                self.page.pop_dialog()
                return
            try:
                aplicar_edicion(record, selector.value, text.value or "")
            except ValueError as exc:
                text.error_text = str(exc)
                self.page.update()
                return
            self.page.pop_dialog()
            self.refresh()
        text.on_submit = save
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ui.dialog_heading("Editar criterio de búsqueda", ft.Icons.EDIT),
            content=ft.Column([selector, text], tight=True, width=400),
            actions=[ft.TextButton(content="Cancelar", on_click=lambda e: self.page.pop_dialog()),
                     ui.button("Guardar", save)]))

    def set_busy(self, busy):
        super().set_busy(busy)
        self.tipo.disabled = busy
        self.vinculos.disabled = busy
        self.extraccion.disabled = busy
        self.connect.disabled = busy
        self.connect.bgcolor = "#E5E5E5" if busy else ui.BURGUNDY
        self.connect.color = "#777777" if busy else ui.WHITE

    async def start_serial(self, e):
        self.start_batch("consultar_con_detalles")

    def start_batch(self, mode):
        if self.running or self.rpc.busy:
            return
        self.prepare()
        pending = pending_siger(self.records)
        if not pending:
            ui.notice(self.page, "SIGER", "No hay consultas pendientes válidas.")
            self.refresh()
            return
        if not self.motor.is_alive():
            ui.notice(self.page, "SIGER", "El motor del navegador no está activo. Reinicia la aplicación.")
            return
        for _, registro in pending:
            self.rpc.precargar(registro.criterios())
        self.begin(len(pending))
        self.motor.cancelar.clear()
        self.status.value = "Preparando consultas…"
        if mode == "consultar_con_detalles":
            opcion = self.extraccion.value or "9"
            limite = min(9, int(opcion)) if opcion.isdigit() else 9
            self.comandos.put((mode, {"pendientes": pending, "limite": limite}))
        else:
            self.comandos.put((mode, pending))
        self.refresh()

    async def stop_batch(self, e):
        self.motor.cancelar.set()
        self.stop.disabled = True
        self.status.value = "Deteniendo al finalizar la consulta en curso…"
        self.page.update()

    async def save(self, e):
        if self.running or not self.records:
            return
        snapshot = deepcopy(self.records)
        try:
            path = await self.save_path("resultados_siger.xlsx")
            if path:
                exportar_excel(snapshot, path)
                self.status.value = f"Excel guardado: {path}"
                self.page.update()
        except Exception as exc:
            ui.notice(self.page, "Exportación", str(exc))

    def drain(self):
        dirty = False
        while True:
            try:
                kind, data = self.avisos.get_nowait()
            except queue.Empty:
                break
            dirty = True
            if kind == "rpc_precargado":
                self.rpc.precargar(data["criterios"], detalle=data["detalle"])
            elif kind == "rpc_ficha_auto":
                self.rpc.guardar_ficha(data["criterios"], data["empresa"], data["detalle"])
            elif kind == "rpc_precarga_error":
                self.rpc.precargar(data["criterios"], error=data["texto"])
            elif kind in ("rpc_fase", "rpc_parcial", "rpc_resultado", "rpc_error"):
                self.rpc.event(kind, data)
            elif kind == "estado":
                value = data["valor"]
                conectado = value in ("ACTIVA", "CONSULTANDO")
                if conectado != self.connected:
                    self.rpc.fin_lote()
                self.connected = conectado
                self.session.value = "CONECTADA" if self.connected else value
                self.session.color = ui.GREEN if self.connected else ui.GOLD if value == "ESPERANDO" else ft.Colors.ON_SURFACE_VARIANT
                self.session_light.bgcolor = "#22C55E" if self.connected else "#F59E0B" if value == "ESPERANDO" else "#9CA3AF"
                self.session_light.border = ft.Border.all(2, "#A7F3D0" if self.connected else "#E5E7EB")
                self.session_badge.bgcolor = "#DCFCE7" if self.connected else ui.GOLD_LIGHT if value == "ESPERANDO" else ui.CREAM
            elif kind in ("log", "error"):
                self.status.value = data["texto"]
                if kind == "error":
                    self.last_error = data["texto"]
            elif kind in ("trabajando", "fila"):
                i = data["indice"]
                if not 0 <= i < len(self.records):
                    continue
                r = self.records[i]
                if self.rpc.registro is r and self.rpc.dialog is not None:
                    self.rpc.cambio_local = True
                if kind == "trabajando":
                    r.estado = "CONSULTANDO"
                else:
                    r.estado, r.registros, r.observacion = data["estado"], data["cantidad"], data["mensaje"]
                    r.fecha = fecha_actual()
                    self.batch_done += 1
                    self.status.value = f"{r.original}: {r.estado}"
            elif kind == "fin":
                self.finish()
                self.rpc.fin_lote()
        if self.rpc.busy and not self.motor.is_alive():
            self.rpc.event("rpc_error", {"solicitud": self.rpc.pending, "texto": "El motor de Chrome se cerró."})
            dirty = True
        if self.running and not self.motor.is_alive():
            self.finish()
            self.rpc.fin_lote()
            self.status.value = "El motor del navegador se cerró. Reinicia la aplicación."
            dirty = True
        if dirty:
            self.rpc.actualizar_abierto()
            self.refresh(update=False)
        return dirty


class NominaPanel(Panel):
    columns = [("Nombre consultado", 300), ("Resultado", 150), ("Núm.", 65), ("Observación", 365)]

    def __init__(self, page, siger):
        super().__init__(page, "Nómina Transparente APF", self.columns, is_siger=False)
        self.siger = siger
        self.avisos = queue.Queue()
        self.cancelar = threading.Event()
        self.worker = None
        self.copy = ft.OutlinedButton(content="Usar personas de SIGER", on_click=self.copy_names)
        self.visible_browser = ft.Checkbox(label="Mostrar navegador (diagnóstico)", value=False)
        self.toolbar.controls.extend([self.copy, self.visible_browser])
        self.detail = ft.OutlinedButton(content="Ver coincidencias", on_click=self.details, disabled=True)
        self.actions.controls.insert(2, self.detail)
        self.include = ft.Checkbox(label="Incluir hoja SIGER", value=False)
        self.actions.controls.append(self.include)
        self.input.on_change = self.change_input
        self.start.on_click = self.start_batch
        self.stop.on_click = self.stop_batch
        self.export.on_click = self.save
        self.status.value = "Listo. No requiere sesión de SIGER."

    async def change_input(self, e):
        if not self.running:
            self.prepare()
            self.refresh()

    def prepare(self):
        self.records = prepare_nomina(self.input.value or "", self.records)
        self.selected = None
        self.detail.disabled = True

    async def copy_names(self, e):
        if self.running:
            return
        self.siger.prepare()
        names = [normalizar(" ".join((r.nombre, r.paterno, r.materno)))
                 for r in self.siger.records if r.tipo == "PERSONA" and r.estado != "REVISAR"]
        names = [n for n in names if len(n.split()) >= 2]
        if not names:
            ui.notice(self.page, "Nómina APF", "No hay personas válidas en SIGER.")
            return
        self.input.value = "\n".join(preparar_nombres((self.input.value or "") + "\n" + "\n".join(names)))
        self.prepare()
        self.refresh()

    def make_row(self, i):
        r = self.records[i]
        cells = [ui.cell(r.consulta, 300), ui.cell(r.estado, 150, color=ui.status_color(r.estado)),
                 ui.cell(r.total, 65), ui.cell(r.observacion, 365)]
        row = ft.Container(ft.Row(cells, spacing=0), border_radius=3,
                           bgcolor=ui.status_background(r.estado, i),
                           border=ft.Border.all(1, ui.BURGUNDY) if i == self.selected else None)
        return ft.GestureDetector(content=row, on_tap=partial(self.select, i),
                                  on_double_tap=partial(self.open_details, i))

    async def open_details(self, i, e):
        if 0 <= i < len(self.records):
            self.selected = i
            self.detail.disabled = not self.records[i].detalles
            self.refresh()
            await self.details(e)

    async def select(self, i, e):
        if 0 <= i < len(self.records):
            self.selected = i
            self.detail.disabled = not self.records[i].detalles
            self.refresh()

    def set_busy(self, busy):
        super().set_busy(busy)
        self.copy.disabled = busy
        self.visible_browser.disabled = busy

    async def start_batch(self, e):
        if self.running:
            return
        self.prepare()
        if not self.records:
            ui.notice(self.page, "Nómina APF", "Ingresa al menos un nombre.")
            return
        pending = [(i, r.consulta) for i, r in enumerate(self.records)
                   if r.estado not in ("ENCONTRADO", "SIN RESULTADOS")]
        if not pending:
            def repeat():
                self.records = [Resultado(r.consulta) for r in self.records]
                self.launch(list(enumerate(r.consulta for r in self.records)))
            ui.notice(self.page, "Nómina APF", "La lista ya fue consultada. ¿Actualizar todos los resultados?", repeat)
            return
        self.launch(pending)

    def launch(self, pending):
        self.begin(len(pending))
        self.cancelar.clear()
        self.status.value = "Abriendo navegador independiente…"
        self.worker = threading.Thread(target=ejecutar_lote,
                                       args=(pending, self.cancelar, self.avisos, self.visible_browser.value),
                                       daemon=True)
        self.worker.start()
        self.refresh()

    async def stop_batch(self, e):
        self.cancelar.set()
        self.stop.disabled = True
        self.status.value = "Deteniendo al finalizar la consulta en curso…"
        self.page.update()

    async def details(self, e):
        if self.selected is None or self.selected >= len(self.records):
            return
        r = self.records[self.selected]
        if not r.detalles:
            ui.notice(self.page, "Detalles del registro", f"{r.consulta}\nResultado: {r.estado}\nNo hay coincidencias detalladas disponibles.")
            return
        def money(v):
            return "" if v is None else f"${v:,.2f}"
        entries = [ft.Container(ft.Column([
            ft.Text(d["nombre"], size=12, weight=ft.FontWeight.BOLD, selectable=True),
            ft.Text(d["institution"], size=11, selectable=True),
            ft.Text(d["puesto"], size=11, selectable=True),
            ft.Text(f"Bruto mensual: {money(d['sueldoBruto'])} | Neto estimado: {money(d['sueldoNeto'])}", size=11),
        ], spacing=3), bgcolor=ui.CREAM, border_radius=6, padding=8) for d in r.detalles]
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ui.dialog_heading(f"{r.consulta} · {r.total} coincidencias"),
            content=ft.Column([
                ft.Text("Coincidencias por nombre; verifica identidad y posibles homónimos.", size=10),
                ft.ListView(controls=entries, expand=True, spacing=5),
            ], width=690, height=360),
            actions=[ui.button("Cerrar", lambda e: self.page.pop_dialog())]))

    async def save(self, e):
        if self.running or not self.records:
            return
        if self.include.value and self.siger.running:
            ui.notice(self.page, "Exportación", "Espera a que finalice SIGER o desmarca Incluir hoja SIGER.")
            return
        records = deepcopy(self.records)
        siger_records = deepcopy(self.siger.records) if self.include.value else None
        try:
            path = await self.save_path("resultados_nomina.xlsx")
            if path:
                exportar_nomina(records, path, siger_records)
                self.status.value = f"Excel guardado: {path}"
                self.page.update()
        except Exception as exc:
            ui.notice(self.page, "Exportación", str(exc))

    def drain(self):
        dirty = False
        while True:
            try:
                kind, data = self.avisos.get_nowait()
            except queue.Empty:
                break
            dirty = True
            if kind == "fase":
                if not self.cancelar.is_set():
                    self.status.value = str(data)
            elif kind == "trabajando":
                self.records[data].estado = "CONSULTANDO"
                if not self.cancelar.is_set():
                    self.status.value = f"Preparando consulta {data + 1}: {self.records[data].consulta}"
            elif kind == "fila":
                i, r = data
                self.records[i] = r
                self.batch_done += 1
                self.status.value = f"{r.consulta}: {r.estado}"
            elif kind == "error":
                self.status.value = str(data)
                self.last_error = str(data)
            elif kind == "fin":
                self.finish()
        if self.running and self.worker is not None and not self.worker.is_alive() and self.avisos.empty():
            self.last_error = self.last_error or "El hilo de Nómina terminó sin notificar el cierre."
            self.finish()
            dirty = True
        if dirty:
            self.detail.disabled = self.selected is None or not self.records[self.selected].detalles
            self.refresh(update=False)
        return dirty


def build_workspace(page, worker_class):
    """Superficie reutilizable para la futura integración con otras herramientas."""
    siger = SigerPanel(page, worker_class)
    nomina = NominaPanel(page, siger)
    pnt = ft.Column([ft.Text("Plataforma Nacional de Transparencia", size=13, weight=ft.FontWeight.BOLD),
                     ft.Text("Este módulo se está implementando.", size=11)], expand=True)
    cedula = CedulaPanel(page)
    siger.cedula = cedula
    panels = [siger.control, nomina.control, pnt]
    for p in panels[1:]:
        p.visible = False

    def tabbar(labels, handler):
        return ft.Tabs(length=len(labels), selected_index=0, on_change=handler,
            content=ft.TabBar(tabs=[ft.Tab(label=t, height=32) for t in labels],
                label_text_style=ft.TextStyle(size=11, weight=ft.FontWeight.W_600),
                unselected_label_text_style=ft.TextStyle(size=11),
                indicator_color=ui.BURGUNDY, label_color=ui.BURGUNDY))

    async def change_track(e):
        for i, panel in enumerate(panels):
            panel.visible = i == track_tabs.selected_index
        page.update()

    track_tabs = tabbar(("Registro Público de Comercio", "Nómina APF", "PNT"), change_track)
    track = ft.Column([track_tabs, ft.Column(panels, expand=True, spacing=0)],
                      expand=True, spacing=3, visible=False)

    # Navegación de módulos: botones sólidos, diferenciados de las subpestañas.
    # Los paneles se conservan montados al cambiar de módulo.
    async def change_main(index, e):
        cedula.control.visible = index == 0
        track.visible = index == 1
        for i, button in enumerate(module_buttons):
            button.bgcolor = ui.BURGUNDY if i == index else ui.WHITE
            button.color = ui.WHITE if i == index else ui.BURGUNDY_DARK
        page.update()

    module_buttons = [
        ft.FilledButton(content=label, icon=icon, height=36, width=164, elevation=0,
            bgcolor=ui.BURGUNDY if i == 0 else ui.WHITE,
            color=ui.WHITE if i == 0 else ui.BURGUNDY_DARK,
            style=ft.ButtonStyle(text_style=ft.TextStyle(size=13, weight=ft.FontWeight.W_600)),
            on_click=partial(change_main, i))
        for i, (label, icon) in enumerate((
            ("Llenar cédula", ft.Icons.DESCRIPTION),
            ("Rastrear empresas", ft.Icons.SEARCH),
        ))
    ]
    navigation = ft.Container(
        ft.Row(module_buttons, spacing=8, alignment=ft.MainAxisAlignment.END),
        bgcolor=ui.BURGUNDY_LIGHT, border_radius=8,
        padding=ft.Padding.symmetric(horizontal=8, vertical=6))
    return ft.Column([navigation, cedula.control, track], expand=True, spacing=6), siger, nomina


def main(page, worker_class):
    ui.configure(page)
    workspace, siger, nomina = build_workspace(page, worker_class)
    closing = False
    drop_queue = queue.Queue()
    drop_footer = ft.Container(height=DROP_HEIGHT_DIP, visible=False)
    drop_zone = WindowsExpedienteDropZone(page.title, lambda paths: drop_queue.put(("paths", paths)),
                                         lambda error: drop_queue.put(("error", None)))
    drop_task = None

    async def help_dialog(e):
        ui.notice(page, f"Ayuda · {ui.APP_TITLE}",
                  "SIGER 2.0 es el Sistema Integral de Gestión Registral, mediante el cual se consulta el Registro Público de Comercio. "
                  "Esta herramienta facilita la consulta por persona o razón social y la exportación de resultados. "
                  "En RPC puedes buscar con un nombre o con nombre y apellido, sin completar los tres campos. "
                  "Para indicar apellidos compuestos o buscar solo por apellido usa Nombre(s) | Paterno | Materno. "
                  "En Llenar cédula, selecciona o arrastra la evaluación, el formato Excel, la HDG y el RCE. Se identifican automáticamente. Revisa los datos antes de exportar. "
                  "Usa Consultar cargos en Nómina APF para completar los vínculos y revisa las coincidencias antes de aplicarlas. "
                  "Conecta Chrome e inicia sesión manualmente para RPC. Nómina APF funciona de forma independiente. "
                  "Pulsa las tarjetas para filtrar, el lápiz para editar y haz doble clic para ver detalles. "
                  "Las coincidencias por nombre no confirman identidad. Importar Archivo queda reservado para Estado de Cuenta Engine.")

    async def close():
        nonlocal closing
        closing = True
        drop_zone.close()
        siger.motor.cancelar.set()
        nomina.cancelar.set()
        siger.cedula.nomina_cancelar.set()
        siger.comandos.put(("salir", None))
        page.window.prevent_close = False
        await page.window.close()

    async def close_window(e):
        if e.type != ft.WindowEventType.CLOSE or closing:
            return
        if siger.running or siger.rpc.busy or nomina.running or siger.cedula.busy or siger.cedula.evaluation:
            async def confirm(e):
                page.pop_dialog()
                await close()
            page.show_dialog(ft.AlertDialog(
                modal=True, title=ui.dialog_heading("Consultas en proceso"),
                content=ft.Text("¿Detener y cerrar? Los resultados que no hayas exportado se perderán."),
                actions=[ft.TextButton(content="Continuar", on_click=lambda e: page.pop_dialog()),
                         ui.button("Detener y cerrar", confirm)]))
        else:
            await close()

    async def poller():
        nonlocal drop_task
        while not closing:
            # La ventana nativa no toca controles Flet desde su hilo.
            cedula = siger.cedula
            active = bool(cedula.control.visible is not False)
            drop_zone.visible = active
            drop_zone.enabled = not cedula.busy
            footer_visible = bool(active and drop_zone.ready and not drop_zone.error)
            drop_dirty = drop_footer.visible != footer_visible
            drop_footer.visible = footer_visible
            paths = []
            while True:
                try:
                    kind, payload = drop_queue.get_nowait()
                except queue.Empty:
                    break
                if kind == "paths":
                    paths.extend(payload)
                else:
                    if not cedula.busy:
                        cedula.status.value = "Zona de arrastre no disponible; utiliza Cargar expediente."
                    drop_dirty = True
            if paths and active and not cedula.busy and (drop_task is None or drop_task.done()):
                accepted = expediente_drop_paths(paths)
                if accepted:
                    drop_task = asyncio.create_task(cedula.load_paths(accepted))
                else:
                    cedula.status.value = "Arrastra archivos PDF, XLSX o XLSM."
                    drop_dirty = True
            changed_s = siger.drain()
            changed_n = nomina.drain()
            for panel in (siger, nomina):
                if panel.running:
                    new = elapsed(panel.started)
                    if panel.clock.value != new:
                        panel.clock.value = new
                        changed_s = True
            if changed_s or changed_n or drop_dirty:
                page.update()
            await asyncio.sleep(0.15)

    page.window.on_event = close_window
    layout = ft.Column([
        ft.Container(ft.Column([*ui.header(ui.APP_TITLE, help_dialog), workspace], spacing=3, expand=True),
                     padding=ft.Padding.symmetric(horizontal=4), expand=True),
        drop_footer,
    ], spacing=3, expand=True)
    page.add(ft.Container(layout, padding=DROP_MARGIN_DIP, expand=True))
    siger.refresh(update=False)
    nomina.refresh(update=False)
    page.update()
    page.run_task(poller)
    drop_zone.start()


def run(worker_class):
    ft.run(lambda page: main(page, worker_class))


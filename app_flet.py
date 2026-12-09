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

PAGE_SIZE = 80
FINAL = ("ENCONTRADO", "SIN RESULTADOS", "ERROR")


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
        self.selected = None
        self.started = None
        self.finished = None
        self.batch_total = self.batch_done = 0
        self.status = ft.Text("Listo.", size=10, color=ft.Colors.ON_SURFACE_VARIANT, expand=True)
        self.clock = ft.Text("00:00", size=11, weight=ft.FontWeight.BOLD)
        self.progress = ft.ProgressBar(value=0, color=ui.GREEN, bgcolor=ui.GREEN_LIGHT, bar_height=5)
        self.values = [ft.Text("0", size=19, weight=ft.FontWeight.BOLD, color=ui.GREEN_DARK)
                       for _ in range(5)]
        self.values[3].color = ui.DANGER
        self.input = ft.TextField(multiline=True, min_lines=3, max_lines=4, text_size=11,
                                  hint_text="Pega un nombre o razón social por línea…" if is_siger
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
        width = sum(w for _, w in columns)
        table = ft.Row([ft.Column([ui.table_header(columns), self.body], width=width,
                                  expand=False, spacing=2)], scroll=ft.ScrollMode.AUTO, expand=True)
        self.toolbar = ft.Row([self.import_button], spacing=6, wrap=True)
        self.actions = ft.Row([self.start, self.stop, self.export], spacing=6, wrap=True)
        self.title_row = ft.Row([ft.Text(title, size=13, weight=ft.FontWeight.BOLD), ft.Container(expand=True)],
                                spacing=6)
        self.control = ft.Column([
            self.title_row, self.toolbar, self.input,
            ft.Row([ui.metric(label, value) for label, value in zip(
                ("Consultas", "Encontrados", "Sin resultados", "Errores / revisar", "Pendientes"),
                self.values)], spacing=6),
            ft.Row([ft.Text("Resultados disponibles", size=12, weight=ft.FontWeight.BOLD),
                    ft.Container(expand=True), self.previous, self.range, self.next], spacing=3),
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
        self.offset = min(self.offset, ((n - 1) // PAGE_SIZE) * PAGE_SIZE if n else 0)
        self.body.controls = [self.make_row(i) for i in range(self.offset, min(n, self.offset + PAGE_SIZE))]
        self.range.value = f"{self.offset + 1}–{min(n, self.offset + PAGE_SIZE)} de {n}" if n else "0 consultas"
        self.previous.disabled = self.offset == 0
        self.next.disabled = self.offset + PAGE_SIZE >= n
        self.export.disabled = not n or self.running
        self.progress.value = self.batch_done / self.batch_total if self.batch_total else 0
        self.clock.value = elapsed(self.started, self.finished)
        if update:
            self.page.update()

    async def prev_page(self, e):
        self.offset = max(0, self.offset - PAGE_SIZE)
        self.refresh()

    async def next_page(self, e):
        if self.offset + PAGE_SIZE < len(self.records):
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
               ("Materno", 130), ("Resultado", 130), ("Núm.", 60)]

    def __init__(self, page, worker_class):
        super().__init__(page, "Consulta de personas y sociedades", self.columns, is_siger=True)
        self.avisos, self.comandos = queue.Queue(), queue.Queue()
        self.motor = worker_class(self.avisos, self.comandos)
        self.connected = False
        self.session = ft.Text("DESCONECTADA", size=10, color=ft.Colors.ON_SURFACE_VARIANT)
        self.connect = ui.button("Conectar Chrome", self.connect_browser, icon=ft.Icons.LANGUAGE)
        self.title_row.controls.extend([self.session, self.connect])
        self.tipo = ft.Dropdown(width=140, value="PERSONA", text_size=11,
                                options=[ft.DropdownOption(key="PERSONA", text="PERSONA"), ft.DropdownOption(key="EMPRESA", text="EMPRESA")],
                                on_select=self.change_input)
        self.toolbar.controls.insert(0, self.tipo)
        self.toolbar.controls.append(ft.Text("Pulsa una celda de criterio para editarla.", size=10))
        self.parallel = ft.OutlinedButton(content="Consultar 2 a la vez (beta)",
                                           on_click=self.start_parallel)
        self.actions.controls.insert(1, self.parallel)
        self.input.on_change = self.change_input
        self.start.on_click = self.start_serial
        self.stop.on_click = self.stop_batch
        self.export.on_click = self.save
        self.status.value = "Conecta Chrome y resuelve el CAPTCHA manualmente."
        self.motor.start()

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
        controls = []
        for field, (_, width) in zip(fields, self.columns):
            edit = None if self.running or (r.tipo == "EMPRESA" and field != "original") else partial(self.edit, i, field)
            controls.append(ui.cell(getattr(r, field), width, handler=edit))
        controls += [ui.cell(r.estado, 130, color=ui.status_color(r.estado), tooltip=r.observacion or r.estado),
                     ui.cell(r.registros, 60)]
        return ft.Container(ft.Row(controls, spacing=0), bgcolor=ui.status_background(r.estado, i), border_radius=3)

    async def edit(self, i, field, e):
        if self.running or not 0 <= i < len(self.records):
            return
        record = self.records[i]
        text = ft.TextField(value=getattr(record, field), autofocus=True, text_size=12)
        async def save(e):
            if self.running or i >= len(self.records) or self.records[i] is not record:
                self.page.pop_dialog()
                return
            try:
                aplicar_edicion(record, field, text.value or "")
            except ValueError as exc:
                text.error_text = str(exc)
                self.page.update()
                return
            self.page.pop_dialog()
            self.refresh()
        text.on_submit = save
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text("Editar criterio de búsqueda", size=14),
            content=ft.Column([ft.Text(field.capitalize(), size=10), text], tight=True, width=400),
            actions=[ft.TextButton(content="Cancelar", on_click=lambda e: self.page.pop_dialog()),
                     ui.button("Guardar", save)]))

    def set_busy(self, busy):
        super().set_busy(busy)
        self.tipo.disabled = busy
        self.parallel.disabled = busy
        self.connect.disabled = busy

    async def start_serial(self, e):
        self.start_batch("consultar")

    async def start_parallel(self, e):
        self.start_batch("consultar_paralelo")

    def start_batch(self, mode):
        if self.running:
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
        self.begin(len(pending))
        self.motor.cancelar.clear()
        self.status.value = "Preparando consultas…"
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
            if kind == "estado":
                value = data["valor"]
                self.connected = value in ("ACTIVA", "CONSULTANDO")
                self.session.value = "● CONECTADA" if self.connected else value
                self.session.color = ui.GREEN if self.connected else ui.GOLD if value == "ESPERANDO" else ft.Colors.ON_SURFACE_VARIANT
            elif kind in ("log", "error"):
                self.status.value = data["texto"]
                if kind == "error":
                    self.last_error = data["texto"]
            elif kind in ("trabajando", "fila"):
                i = data["indice"]
                if not 0 <= i < len(self.records):
                    continue
                r = self.records[i]
                if kind == "trabajando":
                    r.estado = "CONSULTANDO"
                else:
                    r.estado, r.registros, r.observacion = data["estado"], data["cantidad"], data["mensaje"]
                    r.fecha = fecha_actual()
                    self.batch_done += 1
                    self.status.value = f"{r.original}: {r.estado}"
            elif kind == "fin":
                self.finish()
        if self.running and not self.motor.is_alive():
            self.finish()
            self.status.value = "El motor del navegador se cerró. Reinicia la aplicación."
            dirty = True
        if dirty:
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
        return ft.Container(ft.Row(cells, spacing=0), border_radius=3,
                            bgcolor=ui.status_background(r.estado, i),
                            border=ft.Border.all(1, ui.GREEN) if i == self.selected else None,
                            on_click=partial(self.select, i))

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
            modal=True, title=ft.Text(f"{r.consulta} · {r.total} coincidencias", size=14),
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
            if kind == "trabajando":
                self.records[data].estado = "CONSULTANDO"
                self.status.value = f"Consultando: {self.records[data].consulta}"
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
    panels = [siger.control, nomina.control, pnt]
    for p in panels[1:]:
        p.visible = False

    async def change_tab(e):
        for i, panel in enumerate(panels):
            panel.visible = i == tabs.selected_index
        page.update()

    tabs = ft.Tabs(length=3, selected_index=0, on_change=change_tab,
                   content=ft.TabBar(tabs=[ft.Tab(label=t, height=32) for t in ("SIGER 2.0", "Nómina APF", "PNT")],
                                     label_text_style=ft.TextStyle(size=11, weight=ft.FontWeight.W_600),
                                     unselected_label_text_style=ft.TextStyle(size=11),
                                     indicator_color=ui.GREEN, label_color=ui.GREEN))
    return ft.Column([tabs, ft.Column(panels, expand=True, spacing=0)], expand=True, spacing=3), siger, nomina


def main(page, worker_class):
    ui.configure(page)
    workspace, siger, nomina = build_workspace(page, worker_class)
    closing = False

    async def help_dialog(e):
        ui.notice(page, "Ayuda · SIGER Consultas",
                  "Conecta Chrome e inicia sesión manualmente para SIGER. Nómina APF funciona de forma independiente. "
                  "Puedes editar los criterios antes de consultar. Los resultados por nombre son preliminares; "
                  "no confirman identidad. Importar Archivo queda reservado para Estado de Cuenta Engine.")

    async def close():
        nonlocal closing
        closing = True
        siger.motor.cancelar.set()
        nomina.cancelar.set()
        siger.comandos.put(("salir", None))
        page.window.prevent_close = False
        await page.window.close()

    async def close_window(e):
        if e.type != ft.WindowEventType.CLOSE or closing:
            return
        if siger.running or nomina.running:
            async def confirm(e):
                page.pop_dialog()
                await close()
            page.show_dialog(ft.AlertDialog(
                modal=True, title=ft.Text("Consultas en proceso"),
                content=ft.Text("¿Detener y cerrar? Los resultados que no hayas exportado se perderán."),
                actions=[ft.TextButton(content="Continuar", on_click=lambda e: page.pop_dialog()),
                         ui.button("Detener y cerrar", confirm)]))
        else:
            await close()

    async def poller():
        while not closing:
            changed_s = siger.drain()
            changed_n = nomina.drain()
            for panel in (siger, nomina):
                if panel.running:
                    new = elapsed(panel.started)
                    if panel.clock.value != new:
                        panel.clock.value = new
                        changed_s = True
            if changed_s or changed_n:
                page.update()
            await asyncio.sleep(0.15)

    page.window.on_event = close_window
    page.add(ft.Column([*ui.header("SIGER Consultas", help_dialog), workspace], spacing=3, expand=True))
    siger.refresh(update=False)
    nomina.refresh(update=False)
    page.update()
    page.run_task(poller)


def run(worker_class):
    ft.run(lambda page: main(page, worker_class))

"""Panel local de evaluación; ninguna carga de archivos al servidor."""
from __future__ import annotations
import asyncio
import queue
import threading
from pathlib import Path
import flet as ft

import dgec_ui as ui
from cedula import (extraer, mapear, validar_plantilla, exportar, buscar_foto,
                    texto, texto_campo, es_monetario, presente, PERSONALES, TABLAS, vinculos_origen,
                    candidato_vinculo, plan_vinculos, revisar_resultado_vinculo, metadatos_homologados)
from nomina import ejecutar_lote
from cedula_pdf import leer_hdg, leer_rce, conciliar
from cedula import normalizar


def _tabla(title, rows, headers=None):
    headers = list(headers or dict.fromkeys(k for row in rows for k in row))
    if not rows:
        return ft.Column([ft.Text(title, weight=ft.FontWeight.BOLD, size=12),
                          ft.Text("Sin registros declarados", size=11)], spacing=3)
    widths = [max(115, min(310, 7*max(len(h), *(len(texto_campo(h, r.get(h))) for r in rows))+24))
              for h in headers]
    def cell(value, width, header=False, money=False):
        return ft.Container(ft.Text(texto(value), size=11, selectable=not header,
            text_align=ft.TextAlign.RIGHT if money else ft.TextAlign.LEFT,
            color=ui.WHITE if header else None, weight=ft.FontWeight.BOLD if header else None),
            width=width, padding=6)
    table = [ft.Container(ft.Row([cell(h,w,True) for h,w in zip(headers,widths)],
                                  spacing=0), bgcolor=ui.GREEN, border_radius=3)]
    table.extend(ft.Container(ft.Row([cell(texto_campo(h, r.get(h)), w, money=es_monetario(h))
                                      for h,w in zip(headers,widths)],
            spacing=0), bgcolor=ui.WHITE if i%2 == 0 else ui.ROW_ALT)
            for i,r in enumerate(rows))
    return ft.Column([ft.Text(f"{title} ({len(rows)})", weight=ft.FontWeight.BOLD, size=12),
        ft.Row([ft.Column(table, spacing=1)], scroll=ft.ScrollMode.AUTO)], spacing=4)


class CedulaPanel:
    def __init__(self, page):
        self.page = page
        self.evaluation = self.template = self.evaluation_path = None
        self.photo = self.match = None
        self.hdg = self.rce = None
        self.template_warnings = []
        self.busy = False
        self.cargos = {}
        self.cargos_revision = {}
        self.nomina_busy = False
        self.nomina_cancelar = threading.Event()
        self.eval_name = ft.Text("Sin evaluación", size=11, expand=True)
        self.template_name = ft.Text("Sin plantilla", size=11, expand=True)
        self.hdg_name = ft.Text("Sin HDG", size=11, expand=True)
        self.rce_name = ft.Text("Sin RCE", size=11, expand=True)
        self.import_hdg = ft.OutlinedButton(content="Cargar HDG (PDF)", on_click=self.pick_hdg)
        self.import_rce = ft.OutlinedButton(content="Cargar RCE (PDF)", on_click=self.pick_rce)
        self.status = ft.Text("Carga una evaluación y una plantilla de cédula.", size=11)
        self.photo_status = ft.Text("Sin fotografía", size=11)
        self.template_note = ft.Text("", size=11, color=ui.DANGER)
        self.photo_confirm = ft.Checkbox(label="Incluir fotografía y puesto propuestos por el directorio",
                                         value=False, visible=False, on_change=self.confirm_photo)
        self.template_confirm = ft.Checkbox(label="Confirmo que las secciones existentes de la plantilla son correctas",
                                            value=False, visible=False, on_change=self.confirm_template)
        self.import_eval = ui.button("Cargar evaluación", self.pick_evaluation, icon=ft.Icons.UPLOAD_FILE)
        self.import_template = ft.OutlinedButton(content="Cargar formato de cédula", icon=ft.Icons.UPLOAD_FILE,
                                                 on_click=self.pick_template)
        self.clear = ft.OutlinedButton(content="Limpiar expediente", on_click=self.clear_all)
        self.download = ui.button("Descargar formato lleno", self.save, icon=ft.Icons.DOWNLOAD, gold=True, disabled=True)
        self.cargos_status = ft.Text("Completa los cargos públicos de los vínculos mediante Nómina APF.", size=11)
        self.cargos_lookup = ui.button("Consultar cargos en Nómina APF", self.lookup_cargos, icon=ft.Icons.SEARCH, disabled=True)
        self.cargos_review = ft.OutlinedButton(content="Revisar cargos", on_click=self.review_cargos, disabled=True)
        self.cargos_stop = ft.OutlinedButton(content="Detener consulta de cargos", on_click=self.stop_cargos, visible=False)
        self.form_section = ft.Dropdown(label="Tabla de la cédula", width=290, dense=True,
            text_size=12, value="Vínculos", on_select=self.change_section)
        self.meta_section = ft.Dropdown(label="Sección de metadatos", width=290, dense=True,
            text_size=12, value="Identificación", on_select=self.change_section)
        self.cargos_panel = ft.Container(ft.Column([
            ft.Row([self.cargos_lookup, self.cargos_review, self.cargos_stop], wrap=True),
            self.cargos_status], spacing=3), bgcolor=ui.CREAM, border_radius=6, padding=8)
        self.form_profile = ft.Container()
        self.form_table = ft.Container()
        self.meta_profile = ft.Container()
        self.meta_picker = ft.Row([self.meta_section])
        self.meta_table = ft.Container()
        self.meta_warnings = ft.Text("", color=ui.DANGER, size=11, visible=False)
        self.preview = ft.Column([self.form_profile, ft.Row([self.form_section]),
                                  self.cargos_panel, self.form_table], spacing=9, visible=False)
        self.meta_body = ft.Column([self.meta_profile, self.meta_picker, self.meta_table,
                                    self.meta_warnings], spacing=8, visible=False)
        self.metadata = ft.Column([self.meta_body], expand=True, scroll=ft.ScrollMode.AUTO, spacing=10, visible=False)
        self.form = ft.Column([
            ft.Row([self.import_eval, self.eval_name, self.import_template, self.template_name]),
            ft.Row([self.import_hdg, self.hdg_name, self.import_rce, self.rce_name]),
            ft.Row([self.clear, self.download], wrap=True),
            self.status, self.photo_status, self.template_note, self.template_confirm, self.photo_confirm,
            self.preview], expand=True, scroll=ft.ScrollMode.AUTO, spacing=7)
        async def change(e):
            self.form.visible = self.tabs.selected_index == 0
            self.metadata.visible = self.tabs.selected_index == 1
            page.update()
        self.tabs = ft.Tabs(length=2, selected_index=0, on_change=change,
            content=ft.TabBar(tabs=[ft.Tab(label=t, height=32) for t in ("Llenar formato", "Metadatos")],
                label_text_style=ft.TextStyle(size=11, weight=ft.FontWeight.W_600),
                unselected_label_text_style=ft.TextStyle(size=11), indicator_color=ui.GREEN, label_color=ui.GREEN))
        self.control = ft.Column([self.tabs, self.form, self.metadata], expand=True, spacing=3)

    def _controls(self):
        self.import_eval.disabled = self.import_template.disabled = self.clear.disabled = self.busy
        self.import_hdg.disabled = self.import_rce.disabled = self.busy or not self.evaluation
        self.photo_confirm.disabled = self.busy
        self.form_section.disabled = self.meta_section.disabled = self.busy
        self.template_confirm.disabled = self.busy
        self.cargos_lookup.disabled = self.busy or not self.evaluation or not plan_vinculos(self.evaluation)
        self.cargos_review.disabled = self.busy or not self.cargos_revision
        self.cargos_review.visible = bool(self.cargos_revision)
        self.cargos_stop.visible = self.nomina_busy
        self.cargos_stop.disabled = self.nomina_cancelar.is_set()
        self.download.disabled = (self.busy or not self.evaluation or not self.template
            or (bool(self.template_warnings) and not self.template_confirm.value))
        self.page.update()

    def _datos(self):
        return conciliar(self.evaluation, self.hdg, self.rce)

    def _personales(self):
        data = dict(self._datos().personales)
        # No reemplazar el puesto declarado. El directorio es una coincidencia
        # nominal propuesta, no una acreditación de identidad.
        if self.photo_confirm.value and self.match and not (self.hdg and presente(self.hdg.datos.get("Puesto"))):
            data["Puesto"] = self.match.get("despuesto")
        return data

    def _profile(self, data):
        picture = (ft.Image(src=self.photo, width=125, height=155, fit=ft.BoxFit.CONTAIN)
            if self.photo else ft.Container(ft.Text("Sin fotografía", size=11), width=125, height=155,
                bgcolor=ui.CREAM, alignment=ft.Alignment.CENTER))
        info = [_tabla("Datos personales", [data], PERSONALES)]
        if self.match:
            info.append(ft.Text("Coincidencia nominal única del directorio; verifica identidad"
                if self.photo_confirm.value else "Registro del directorio no seleccionado para exportar",
                size=11, color=ui.GREEN_DARK))
            directorio = {
                "Nombre publicado": " ".join(texto(self.match.get(k)) for k in ("nombre", "paterno", "materno")).strip(),
                "No. personal": self.match.get("nopersonal"),
                "Nivel": self.match.get("cvepres"),
                "Cargo publicado": self.match.get("despuesto"),
            }
            info.append(_tabla("Directorio público", [directorio], tuple(directorio)))
        return ft.Container(ft.Row([picture, ft.Column(info, expand=True, spacing=8)],
                                   vertical_alignment=ft.CrossAxisAlignment.START),
                            bgcolor=ui.WHITE, border_radius=8, padding=8)

    async def change_section(self, e):
        self.render()

    @staticmethod
    def _selector(selector, sections, default=None):
        selector.options = [ft.DropdownOption(key=title, text=f"{title} ({len(rows)})")
                            for title, rows in sections.items()]
        if selector.value not in sections:
            selector.value = default if default in sections else next(iter(sections), None)
        return selector.value

    def render(self):
        self.preview.visible = self.meta_body.visible = self.evaluation is not None
        if self.evaluation:
            personales = self._personales()
            self.form_profile.content = self._profile(personales)
            data = self._datos()
            tables = mapear(data, cargos=self.cargos)
            if "Cédulas profesionales" in data.secciones:
                tables["Trayectoria académica"] = data.secciones["Cédulas profesionales"]
            section = self._selector(self.form_section, tables, "Vínculos")
            self.cargos_panel.visible = section == "Vínculos"
            self.form_table.content = _tabla(section, tables[section], TABLAS[section][1] if section in TABLAS else ("Cedula",)) if section else None
            self.meta_profile.content = self._profile(personales)
            sections = metadatos_homologados(data)
            section = self._selector(self.meta_section, sections, "Identificación")
            self.meta_picker.visible = self.meta_table.visible = bool(section)
            self.meta_table.content = _tabla(section, sections[section]) if section else None
            self.meta_warnings.value = "\n".join(data.avisos)
            self.meta_warnings.visible = bool(data.avisos)
        else:
            # Quitar contenido del expediente anterior, incluso de controles ocultos.
            self.form_profile.content = self.form_table.content = None
            self.meta_profile.content = self.meta_table.content = None
            self.meta_warnings.value = ""
            self.meta_warnings.visible = False
            self.form_section.options = self.meta_section.options = []
        self._controls()

    async def _path(self, extensions):
        files = await ft.FilePicker().pick_files(allow_multiple=False,
            file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=extensions)
        return Path(files[0].path) if files and files[0].path else None

    def _reset_documents(self):
        self.hdg = self.rce = None
        self.hdg_name.value = "Sin HDG"
        self.rce_name.value = "Sin RCE"

    async def pick_hdg(self, e):
        await self._pick_pdf("hdg", leer_hdg)

    async def pick_rce(self, e):
        await self._pick_pdf("rce", leer_rce)

    async def _pick_pdf(self, kind, reader):
        if self.busy or not self.evaluation:
            return
        self.busy = True
        self._controls()
        try:
            path = await self._path(["pdf"])
            if path is None:
                return
            self.status.value = f"Leyendo {kind.upper()} localmente…"
            self._controls()
            document = await asyncio.to_thread(reader, path)
            # Validar identidad y conciliación antes de sustituir una fuente.
            conciliar(self.evaluation, document if kind == "hdg" else self.hdg,
                      document if kind == "rce" else self.rce)
            setattr(self, kind, document)
            getattr(self, kind+"_name").value = path.name
            self.status.value = f"{kind.upper()} procesado. Revisa los datos conciliados y avisos en Metadatos."
        except Exception as exc:
            self.status.value = str(exc) if isinstance(exc, ValueError) else f"No se pudo leer {kind.upper()}. Revisa los requisitos locales de OCR y el formato."
        finally:
            self.busy = False
            self.render()

    async def pick_evaluation(self, e):
        if self.busy:
            return
        self.busy = True
        self._controls()
        try:
            path = await self._path(["xlsm", "xlsx"])
        except Exception:
            path = None
            self.status.value = "No fue posible seleccionar el archivo."
        if path is None:
            self.busy = False
            self._controls()
            return
        # Nunca mezclar datos de dos expedientes, ni conservar una foto anterior.
        self.evaluation = self.photo = self.match = None
        self._reset_documents()
        self.reset_cargos()
        self.form_section.value = "Vínculos"
        self.meta_section.value = "Identificación"
        self.evaluation_path = None
        self.photo_confirm.value = self.photo_confirm.visible = False
        self.eval_name.value = path.name
        self.photo_status.value = "Sin fotografía"
        self.status.value = "Extrayendo metadatos localmente…"
        self.render()
        try:
            self.evaluation = await asyncio.to_thread(extraer, path)
            self.evaluation_path = path
            self.status.value = "Evaluación extraída. Revisa los metadatos y el formato."
            self.render()
            await self._fetch()
        except Exception as exc:
            self.status.value = str(exc) if isinstance(exc, ValueError) else "No se pudo leer la evaluación."
        finally:
            self.busy = False
            self.render()

    async def pick_template(self, e):
        if self.busy:
            return
        self.busy = True
        self._controls()
        try:
            path = await self._path(["xlsx"])
        except Exception:
            path = None
            self.status.value = "No fue posible seleccionar el archivo."
        if path is None:
            self.busy = False
            self._controls()
            return
        self.template = None
        self.template_warnings = []
        self.template_confirm.value = self.template_confirm.visible = False
        self.template_note.value = ""
        self.template_name.value = path.name
        self._controls()
        try:
            self.template_warnings = await asyncio.to_thread(validar_plantilla, path)
            self.template = path
            self.template_note.value = "\n".join(self.template_warnings)
            self.template_confirm.visible = bool(self.template_warnings)
            self.status.value = "Formato validado."
        except Exception as exc:
            self.status.value = str(exc) if isinstance(exc, ValueError) else "No se pudo leer la plantilla."
        finally:
            self.busy = False
            self.render()

    async def _fetch(self):
        self.photo = self.match = None
        self.photo_confirm.value = self.photo_confirm.visible = False
        self.photo_status.value = "Consultando únicamente nombre y apellidos en el directorio público…"
        self.render()
        try:
            self.photo, self.match, self.photo_status.value = await asyncio.to_thread(buscar_foto, self.evaluation.personales)
            self.photo_confirm.visible = self.match is not None
            # Una foto propuesta procede de una única coincidencia exacta.
            # Preseleccionar su inclusión evita exportar accidentalmente sin imagen.
            self.photo_confirm.value = self.photo is not None and self.match is not None
            if self.photo_confirm.value:
                self.photo_status.value = "Fotografía disponible; se incluirá en el Excel. Verifica que corresponde a la persona."
        except Exception:
            self.photo_status.value = "Directorio o fotografía no disponibles. Puedes exportar sin imagen."
        self.render()

    async def confirm_photo(self, e):
        if self.match:
            self.photo_status.value = ("Se incluirá el registro propuesto y la fotografía disponible. Verifica identidad."
                if self.photo_confirm.value else
                "Inclusión desmarcada. Se exportará sin fotografía ni puesto del directorio.")
        self.render()

    async def confirm_template(self, e):
        self._controls()

    def reset_cargos(self):
        self.cargos.clear()
        self.cargos_revision.clear()
        self.cargos_status.value = "Completa los cargos públicos de los vínculos mediante Nómina APF."

    async def lookup_cargos(self, e):
        if self.busy or not self.evaluation:
            return
        plan = plan_vinculos(self.evaluation)
        if not plan:
            return
        async def start(e):
            self.page.pop_dialog()
            if self.busy or not self.evaluation:
                return
            await self._fetch_cargos()
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text("Consultar vínculos en Nómina APF"),
            content=ft.Text(f"Se consultarán {len(plan)} nombres distintos en el portal público. "
                "No se envían relaciones familiares, teléfonos, edades ni el archivo Excel. "
                "Revisa las coincidencias antes de incorporarlas a la cédula.", size=12),
            actions=[ft.TextButton(content="Cancelar", on_click=lambda e: self.page.pop_dialog()),
                     ui.button("Consultar", start)]))

    async def _fetch_cargos(self):
        origen = list(vinculos_origen(self.evaluation))
        plan = plan_vinculos(self.evaluation)
        nombres = list(plan)
        self.nomina_cancelar.clear()
        self.busy = self.nomina_busy = True
        self.cargos_revision.clear()
        self.cargos_status.value = f"Consultando Nómina APF: 0 de {len(nombres)}…"
        self._controls()
        avisos = queue.Queue()
        # Reutilizar el motor y una sola sesión de navegación para todos los nombres.
        task = asyncio.create_task(asyncio.to_thread(ejecutar_lote,
            list(enumerate(nombres)), self.nomina_cancelar, avisos))
        resultados = {}
        procesadas = set()
        error_lote = False
        try:
            while True:
                dirty = False
                while True:
                    try:
                        kind, data = avisos.get_nowait()
                    except queue.Empty:
                        break
                    if kind == "fila":
                        i, r = data
                        if 0 <= i < len(nombres):
                            procesadas.add(i)
                            # Guardar sólo candidatos y estado; los sueldos no se conservan.
                            for indice in plan[nombres[i]]:
                                row, _ = origen[indice]
                                resultados[indice] = revisar_resultado_vinculo(texto(row.get("Nombre")), r)
                            self.cargos_status.value = f"Nómina APF: {len(procesadas)} de {len(nombres)} consultas terminadas."
                        dirty = True
                    elif kind == "error":
                        error_lote = True
                        dirty = True
                    elif kind == "fase" and not self.nomina_cancelar.is_set():
                        self.cargos_status.value = f"Nómina APF ({len(procesadas)}/{len(nombres)}): {data}"
                        dirty = True
                if dirty:
                    self.page.update()
                if task.done() and avisos.empty():
                    await task
                    break
                await asyncio.sleep(0.15)
        except Exception:
            error_lote = True
            self.nomina_cancelar.set()
            try:
                await task
            except Exception:
                pass
        finally:
            self.busy = self.nomina_busy = False
            elegibles = {i for indices in plan.values() for i in indices}
            self.cargos_revision = {
                i: resultados.get(i, (motivo or ("Pendiente de consulta" if i in elegibles else
                                                 "Nombre excluido por coincidir con un menor declarado"), []))
                for i, (row, edad) in enumerate(origen)
                for _, motivo in (candidato_vinculo(row, edad),)
            }
            encontrados = sum(bool(candidates) for _, candidates in self.cargos_revision.values())
            self.cargos_status.value = (f"{encontrados} vínculos con candidatos de cargo. "
                "Revisa las coincidencias; no acreditan identidad ni vigencia del cargo por sí solas.")
            if self.nomina_cancelar.is_set() or error_lote:
                self.cargos_status.value += " Consulta detenida o incompleta; puedes reintentar."
            self.render()
        if self.cargos_revision:
            await self.review_cargos(None)

    async def stop_cargos(self, e):
        self.nomina_cancelar.set()
        self.cargos_status.value = "Deteniendo al finalizar la consulta en curso…"
        self._controls()

    async def review_cargos(self, e):
        if self.busy or not self.evaluation or not self.cargos_revision:
            return
        origen = list(vinculos_origen(self.evaluation))
        controls, selectors = [], {}
        for i, (row, _) in enumerate(origen):
            estado, candidates = self.cargos_revision.get(i, ("Pendiente de consulta", []))
            titulo = " · ".join(filter(None, (texto(row.get("Nombre")) or "Sin nombre",
                                                texto(row.get("Especifique")))))
            items = [ft.Text(titulo, size=12, weight=ft.FontWeight.BOLD),
                     ft.Text(estado, size=11)]
            if candidates:
                options = [ft.DropdownOption(key="omit", text="No incorporar")]
                options.extend(ft.DropdownOption(key=str(j), text=f"{c.institucion} — {c.puesto}")
                               for j, c in enumerate(candidates))
                # Preseleccionar sólo candidatos únicos; nunca elegir por el usuario entre homónimos.
                seleccion = next((str(j) for j, c in enumerate(candidates) if self.cargos.get(i) == c),
                                 "0" if len(candidates) == 1 and normalizar(candidates[0].nombre) == normalizar(row.get("Nombre")) else "omit")
                selector = ft.Dropdown(options=options, value=seleccion, text_size=11, expand=True)
                selectors[i] = (selector, candidates)
                items.append(ft.Row([selector]))
                for c in candidates:
                    items.append(ft.Text(f"{c.nombre} | {c.institucion} | {c.puesto}", size=10, selectable=True))
            controls.append(ft.Container(ft.Column(items, spacing=4), padding=8, bgcolor=ui.CREAM, border_radius=5))
        async def apply(e):
            # Sólo se aplican los candidatos expresamente revisados en este diálogo.
            seleccionados = {}
            for i, (selector, candidates) in selectors.items():
                value = selector.value
                if value is not None and value.isdigit() and int(value) < len(candidates):
                    seleccionados[i] = candidates[int(value)]
            self.cargos = seleccionados
            self.page.pop_dialog()
            self.cargos_status.value = f"{len(self.cargos)} vínculos con cargo incorporado desde Nómina APF."
            self.render()
        self.page.show_dialog(ft.AlertDialog(
            modal=True, title=ft.Text("Revisar cargos públicos de los vínculos"),
            content=ft.Column([
                ft.Text("Confirma que corresponden a la persona. Nómina APF muestra puestos publicados; "
                        "no certifica identidad ni vigencia. Los candidatos únicos con nombre en el mismo orden están preseleccionados. "
                        "Aplicar sustituye la selección anterior de cargos.", size=11),
                ft.ListView(controls=controls, expand=True, spacing=6),
            ], width=720, height=410),
            actions=[ft.TextButton(content="Cancelar", on_click=lambda e: self.page.pop_dialog()),
                     ui.button("Aplicar cargos seleccionados", apply)]))

    async def clear_all(self, e):
        if self.busy:
            return
        self.evaluation = self.evaluation_path = self.photo = self.match = None
        self._reset_documents()
        self.reset_cargos()
        self.photo_confirm.value = self.photo_confirm.visible = False
        self.template_confirm.value = False
        self.eval_name.value = "Sin evaluación"
        self.status.value = "Expediente eliminado de la sesión. La plantilla permanece cargada."
        self.photo_status.value = "Sin fotografía"
        self.render()

    async def save(self, e):
        if self.download.disabled or self.busy:
            return
        self.busy = True
        self._controls()
        try:
            path = await ft.FilePicker().save_file(dialog_title="Guardar cédula llena",
                file_name="cedula_llena.xlsx", file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=["xlsx"])
        except Exception:
            path = None
            self.status.value = "No fue posible seleccionar el destino."
        if not path:
            self.busy = False
            self._controls()
            return
        dst = Path(path)
        if dst.suffix.lower() != ".xlsx":
            dst = dst.with_suffix(".xlsx")
        if dst.resolve() == self.evaluation_path.resolve():
            self.busy = False
            self._controls()
            ui.notice(self.page, "Exportación", "No puedes sobrescribir la evaluación.")
            return
        self.busy = True
        self.status.value = "Generando una copia del formato…"
        self._controls()
        try:
            from dataclasses import replace
            data = replace(self._datos(), personales=self._personales())
            await asyncio.to_thread(exportar, self.template, dst, data,
                                    self.photo if self.photo_confirm.value else None, cargos=dict(self.cargos))
            self.status.value = "Cédula llena guardada correctamente."
            ui.notice(self.page, "Cédula", "Se guardó una copia del formato lleno.")
        except Exception as exc:
            self.status.value = str(exc) if isinstance(exc, ValueError) else "No se pudo guardar la cédula. Verifica que el Excel esté cerrado."
        finally:
            self.busy = False
            self.render()

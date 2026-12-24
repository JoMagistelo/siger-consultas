"""Panel local de evaluación; ninguna carga de archivos al servidor."""
from __future__ import annotations
import asyncio
import queue
import threading
from pathlib import Path
import flet as ft

import dgec_ui as ui
from cedula import (mapear, exportar, buscar_foto,
                    texto, texto_campo, es_monetario, presente, PERSONALES, TABLAS, vinculos_origen,
                    candidato_vinculo, plan_vinculos, revisar_resultado_vinculo, metadatos_homologados)
from nomina import ejecutar_lote
from cedula_pdf import conciliar, partes_nombre, DiscrepanciaRFC, DiscrepanciaCURP, opciones_curp
from expediente import TIPOS, Documento, clasificar_lote, resolver_complementos, verificar_complemento
from cedula import normalizar


def _tabla(title, rows, headers=None):
    headers = list(headers or dict.fromkeys(k for row in rows for k in row))
    if not rows:
        return ft.Column([ft.Text(title, weight=ft.FontWeight.BOLD, size=12),
                          ft.Text("Sin registros disponibles", size=11)], spacing=3)
    widths = [max(115, min(310, 7*max(len(h), *(len(texto_campo(h, r.get(h))) for r in rows))+24))
              for h in headers]
    def cell(value, width, header=False, money=False):
        return ft.Container(ft.Text(texto(value), size=11, selectable=not header,
            text_align=ft.TextAlign.RIGHT if money else ft.TextAlign.LEFT,
            color=ui.WHITE if header else None, weight=ft.FontWeight.BOLD if header else None),
            width=width, padding=6)
    table = [ft.Container(ft.Row([cell(h,w,True) for h,w in zip(headers,widths)],
                                  spacing=0), bgcolor=ui.BURGUNDY_DARK, border_radius=3)]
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
        self.pending_hdg = None
        self.confirmed_rfc = False
        self.curp_elegida = None
        self.template_warnings = []
        self.doc_paths = {}
        self.load_errors = []
        self.busy = False
        self.cargos = {}
        self.cargos_revision = {}
        self.nomina_busy = False
        self.nomina_cancelar = threading.Event()
        self.file_cards = {}
        for key, title in TIPOS.items():
            icon = ft.Icon(ft.Icons.PENDING_OUTLINED, color=ui.GOLD, size=19)
            state = ft.Text("Pendiente", size=10, color=ui.GOLD)
            filename = ft.Text("Sin archivo", size=10, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
            card = ft.Container(ft.Column([
                ft.Row([icon, ft.Text(title, size=11, weight=ft.FontWeight.W_600,
                                     color=ui.BURGUNDY_DARK, expand=True)], spacing=5),
                state, filename], spacing=3), padding=9, border_radius=7,
                bgcolor=ui.GOLD_LIGHT, border=ft.Border.all(1, "#E5E0DE"), expand=True)
            self.file_cards[key] = (card, icon, state, filename)
        self.status = ft.Text("Selecciona o arrastra los archivos del expediente.", size=11, expand=True)
        self.file_summary = ft.Text("0 de 4 documentos · Faltan los cuatro archivos", size=11,
                                    weight=ft.FontWeight.W_600, color=ui.BURGUNDY_DARK)
        self.file_errors = ft.Text("", size=11, color=ui.DANGER, selectable=True, visible=False)
        self.photo_status = ft.Text("", size=11, visible=False)
        self.template_note = ft.Text("", size=11, color=ui.DANGER)
        self.photo_confirm = ft.Checkbox(label="Incluir fotografía y puesto propuestos por el directorio",
                                         value=False, visible=False, on_change=self.confirm_photo)
        self.rfc_confirm = ft.Checkbox(label="", value=False, visible=False, on_change=self.confirm_rfc)
        self.curp_note = ft.Text("", size=11, color=ui.BURGUNDY_DARK, selectable=True, visible=False)
        self.curp_select = ft.Dropdown(label="CURP para la cédula", width=370, dense=True,
            text_size=12, enable_search=False, visible=False, on_select=self.choose_curp)
        self.template_confirm = ft.Checkbox(label="Confirmo que las secciones existentes de la plantilla son correctas",
                                            value=False, visible=False, on_change=self.confirm_template)
        self.import_expediente = ui.button("Cargar expediente", self.pick_expediente, icon=ft.Icons.UPLOAD_FILE)
        self.clear = ft.IconButton(icon=ft.Icons.DELETE_OUTLINE, tooltip="Limpiar expediente",
                                  on_click=self.clear_all, visible=False)
        self.download = ui.button("Descargar cédula", self.save, icon=ft.Icons.DOWNLOAD, gold=True, disabled=True)
        self.loading = ft.ProgressRing(width=20, height=20, stroke_width=2, color=ui.BURGUNDY, visible=False)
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
            ft.Container(ft.Column([
                ft.Row([self.import_expediente, self.loading, self.status, self.clear, self.download],
                       spacing=7, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self.file_summary,
                ft.Row([v[0] for v in self.file_cards.values()], spacing=8),
                self.file_errors, self.rfc_confirm, self.curp_note, self.curp_select,
            ], spacing=7), bgcolor=ui.WHITE, padding=10, border_radius=7,
                border=ft.Border.all(1, "#E5E0DE")),
            self.photo_status, self.template_note, self.template_confirm, self.photo_confirm,
            self.preview], expand=True, scroll=ft.ScrollMode.AUTO, spacing=7)
        async def change(e):
            self.form.visible = self.tabs.selected_index == 0
            self.metadata.visible = self.tabs.selected_index == 1
            page.update()
        self.tabs = ft.Tabs(length=2, selected_index=0, on_change=change,
            content=ft.TabBar(tabs=[ft.Tab(label=t, height=32) for t in ("Llenar formato", "Metadatos")],
                label_text_style=ft.TextStyle(size=11, weight=ft.FontWeight.W_600),
                unselected_label_text_style=ft.TextStyle(size=11), indicator_color=ui.BURGUNDY, label_color=ui.BURGUNDY))
        self.control = ft.Column([self.tabs, self.form, self.metadata], expand=True, spacing=3)

    def _controls(self):
        self.import_expediente.disabled = self.clear.disabled = self.busy
        ui.paint_button(self.import_expediente, enabled=not self.busy)
        self.clear.visible = bool(self.doc_paths)
        self.loading.visible = self.busy
        self.photo_status.visible = self.evaluation is not None
        self.photo_confirm.disabled = self.busy
        self.form_section.disabled = self.meta_section.disabled = self.busy
        self.template_confirm.disabled = self.busy
        self.rfc_confirm.disabled = self.busy
        self.curp_select.disabled = self.busy
        reviewable = curp_reviewable = False
        review_hdg = (self.hdg if self.confirmed_rfc or self.curp_elegida
                      else (self.pending_hdg.datos if self.pending_hdg else None))
        if self.evaluation is not None and review_hdg is not None and self.rce is not None:
            try:
                verificar_complemento(self.evaluation,"hdg",review_hdg,rce=self.rce)
            except DiscrepanciaRFC:
                reviewable = True
            except DiscrepanciaCURP:
                curp_reviewable = True
            except ValueError:
                pass
        self.rfc_confirm.visible = reviewable
        self.rfc_confirm.value = self.confirmed_rfc
        if reviewable:
            self.rfc_confirm.label = (f"Confirmo que HDG (RFC {review_hdg.datos.get('RFC')}) y RCE "
                f"(RFC {self.rce.rfc}) son de la misma persona; conservar RFC de la HDG.")
        else:
            self.rfc_confirm.label = ""
        self.curp_note.visible = self.curp_select.visible = curp_reviewable
        if curp_reviewable:
            original = self.evaluation.personales
            h = review_hdg.datos
            choices = opciones_curp(original, h)
            self.curp_note.value = (f"CSE: {texto(original.get('CURP'))}  ·  HDG: {texto(h.get('CURP'))}. "
                                    "Nombre y RFC corroborados. Elige el dato a exportar tras cotejar los documentos.")
            self.curp_select.options = [ft.DropdownOption(key=source, text=f"{source}: {value}")
                                        for source, value in choices.items()]
            self.curp_select.value = self.curp_elegida
        else:
            self.curp_note.value = ""
            self.curp_select.options = []
            self.curp_select.value = None
        self.cargos_lookup.disabled = self.busy or not self.evaluation or not plan_vinculos(self.evaluation)
        ui.paint_button(self.cargos_lookup, enabled=not self.cargos_lookup.disabled)
        self.cargos_review.disabled = self.busy or not self.cargos_revision
        self.cargos_review.visible = bool(self.cargos_revision)
        self.cargos_stop.visible = self.nomina_busy
        self.cargos_stop.disabled = self.nomina_cancelar.is_set()
        present = {"evaluation": self.evaluation, "template": self.template, "hdg": self.hdg, "rce": self.rce}
        missing = [TIPOS[k] for k, v in present.items() if v is None]
        for k,(card,icon,state,filename) in self.file_cards.items():
            loaded = present[k] is not None
            verified = loaded and (self.evaluation is not None or k == "template")
            warning = bool(getattr(present[k], "avisos", []))
            icon.name = (ft.Icons.ERROR_OUTLINE if verified and warning else
                         ft.Icons.CHECK_CIRCLE_OUTLINE if verified else ft.Icons.PENDING_OUTLINED)
            icon.color = state.color = ui.GREEN if verified and not warning else ui.GOLD
            state.value = ("Validado con avisos" if warning else "Validado") if verified else "Recibido; falta CSE" if loaded else "Pendiente"
            filename.value = self.doc_paths[k].name if loaded and k in self.doc_paths else "Sin archivo"
            if k == "hdg" and not loaded and self.pending_hdg:
                state.value = ("Recibida; selecciona el CURP" if curp_reviewable
                               else "Recibida; falta corroborar identidad")
                filename.value = self.pending_hdg.ruta.name
            filename.tooltip = filename.value
            card.bgcolor = ui.GREEN_LIGHT if verified and not warning else ui.GOLD_LIGHT
        if curp_reviewable and self.pending_hdg:
            absent = [title for title in missing if title != TIPOS["hdg"]]
            self.file_summary.value = (f"{4-len(missing)} de 4 documentos validados · "
                                       "HDG recibida: elige el CURP para continuar")
            if absent:
                self.file_summary.value += " · Faltan: " + ", ".join(absent)
        else:
            self.file_summary.value = f"{4-len(missing)} de 4 documentos" + (
                " · Faltan: " + ", ".join(missing) if missing else " · Expediente completo")
        warnings = list(dict.fromkeys([*(a for d in (self.evaluation, self.hdg, self.rce)
                                        for a in getattr(d, "avisos", [])),
                                        *(self.meta_warnings.value or "").splitlines()]))
        self.file_errors.value = "\n".join([*self.load_errors, *warnings])
        self.file_errors.visible = bool(self.load_errors or warnings)
        self.download.disabled = bool(self.busy or missing or
            (self.template_warnings and not self.template_confirm.value))
        ui.paint_button(self.download, enabled=not self.download.disabled, gold=True)
        self.download.tooltip = ("Carga los cuatro documentos y confirma las advertencias de la plantilla."
                                 if self.download.disabled else "Guardar una copia de la cédula")
        self.page.update()

    def _datos(self):
        return conciliar(self.evaluation, self.hdg, self.rce, confirmar_rfc=self.confirmed_rfc,
                         curp_elegida=self.curp_elegida)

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

    def _reset_documents(self):
        self.hdg = self.rce = None
        self.pending_hdg = None
        self.confirmed_rfc = False
        self.curp_elegida = None
        self.doc_paths.pop("hdg", None)
        self.doc_paths.pop("rce", None)

    async def pick_expediente(self, e):
        if self.busy:
            return
        self.busy = True
        self._controls()
        try:
            files = await ft.FilePicker().pick_files(dialog_title="Selecciona los documentos del expediente",
                allow_multiple=True, file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["pdf", "xlsx", "xlsm"])
            paths = [f.path for f in (files or []) if f.path]
        except Exception:
            paths = []
            self.status.value = "No fue posible seleccionar los archivos."
        finally:
            self.busy = False
            self._controls()
        if paths:
            await self.load_paths(paths)

    async def load_paths(self, paths):
        """Ruta común del selector múltiple y la zona de arrastre nativa."""
        if self.busy or not paths:
            return
        self.busy = True
        self.tabs.selected_index = 0
        self.form.visible, self.metadata.visible = True, False
        previous_name = partes_nombre(self._datos().personales) if self.evaluation is not None else None
        previous_pending = self.pending_hdg is not None
        self.load_errors = []
        self.status.value = "Identificando y leyendo documentos localmente…"
        self._controls()
        try:
            docs, errors = await asyncio.to_thread(clasificar_lote, paths)
            self.load_errors = errors
            new_eval = docs.get("evaluation")
            if new_eval:
                # Una CSE nueva nunca hereda los documentos ni la foto de otra.
                if self.evaluation is not None:
                    self._reset_documents()
                self.evaluation = new_eval.datos
                self.evaluation_path = new_eval.ruta
                self.doc_paths["evaluation"] = new_eval.ruta
                self.photo = self.match = None
                self.photo_confirm.value = self.photo_confirm.visible = False
                self.photo_status.value = ""
                self.reset_cargos()
                self.form_section.value, self.meta_section.value = "Vínculos", "Identificación"
            if "template" in docs:
                d = docs["template"]
                self.template = d.ruta
                self.doc_paths["template"] = d.ruta
                self.template_warnings = d.datos
                self.template_note.value = "\n".join(d.datos)
                self.template_confirm.value = False
                self.template_confirm.visible = bool(d.datos)
            # Probar ambas fuentes como pareja, incluso cuando llegan por separado.
            # Los datos pendientes no participan en metadatos ni en exportación.
            candidates = {"hdg": [], "rce": []}
            for kind in candidates:
                if kind in docs:
                    candidates[kind].append(docs[kind])
                old = getattr(self, kind)
                if old is not None and kind in self.doc_paths:
                    candidates[kind].append(Documento(kind, self.doc_paths[kind], old))
            if self.pending_hdg is not None:
                candidates["hdg"].append(self.pending_hdg)
            confirmed_pair = (self.hdg, self.rce) if self.confirmed_rfc else None
            curp_pair = (self.hdg, self.rce, self.curp_elegida) if self.curp_elegida else None
            chosen, self.pending_hdg, rejected = resolver_complementos(
                self.evaluation, candidates["hdg"], candidates["rce"], pareja_confirmada=confirmed_pair,
                pareja_curp_confirmada=curp_pair)
            self.curp_elegida = (curp_pair[2] if curp_pair and "hdg" in chosen and "rce" in chosen
                and chosen["hdg"].datos is curp_pair[0] and chosen["rce"].datos is curp_pair[1] else None)
            self.load_errors.extend(rejected)
            self.confirmed_rfc = bool(confirmed_pair and "hdg" in chosen and "rce" in chosen
                and chosen["hdg"].datos is confirmed_pair[0] and chosen["rce"].datos is confirmed_pair[1])
            for kind in candidates:
                d = chosen.get(kind)
                setattr(self, kind, d.datos if d else None)
                if d:
                    self.doc_paths[kind] = d.ruta
                else:
                    self.doc_paths.pop(kind, None)
            current_name = partes_nombre(self._datos().personales) if self.evaluation is not None else None
            notices = self._datos().avisos if self.evaluation is not None else []
            self.status.value = ("Documentos procesados. Revisa las incidencias." if self.load_errors
                                 else "Documentos procesados. Revisa los avisos." if notices
                                 else "Documentos identificados y procesados correctamente.")
            if self.pending_hdg:
                # Evitar conservar una fotografía de un nombre con campos aún por corroborar.
                self.photo = self.match = None
                self.photo_confirm.value = self.photo_confirm.visible = False
                self.photo_status.value = "Fotografía pendiente hasta corroborar nombre y apellidos."
            elif self.evaluation is not None and (new_eval or previous_name != current_name or previous_pending):
                # La búsqueda usa las partes conciliadas, no la distribución errónea de la CSE.
                self.photo = self.match = None
                self.photo_confirm.value = self.photo_confirm.visible = False
                self.render()
                await self._fetch()
        except Exception:
            self.status.value = "No se pudo completar la carga. Revisa los archivos y vuelve a intentarlo."
        finally:
            self.busy = False
            self.render()

    async def choose_curp(self, e):
        """Conservar ambas fuentes, aplicar sólo el CURP seleccionado a la copia."""
        if self.busy or not self.evaluation or not self.rce:
            self._controls()
            return
        source = self.curp_select.value
        pending = self.pending_hdg
        h = pending.datos if pending else self.hdg if self.curp_elegida else None
        if not h:
            self._controls()
            return
        try:
            try:
                verificar_complemento(self.evaluation, "hdg", h, rce=self.rce)
            except DiscrepanciaCURP:
                pass
            else:
                self._controls()
                return
            verificar_complemento(self.evaluation, "hdg", h, rce=self.rce, curp_elegida=source)
            verificar_complemento(self.evaluation, "rce", self.rce, hdg=h, curp_elegida=source)
        except ValueError:
            self.status.value = "Selecciona un CURP válido de las fuentes corroboradas."
            self._controls()
            return
        self.curp_elegida = source
        if pending:
            self.hdg = h
            self.doc_paths["hdg"] = pending.ruta
            self.pending_hdg = None
            self.load_errors = [a for a in self.load_errors if not a.startswith(pending.ruta.name+":")]
        self.status.value = f"CURP de la {source} seleccionado para la cédula. Revisa los avisos."
        if pending:
            self.busy = True
            try:
                self.render()
                await self._fetch()
            finally:
                self.busy = False
                self.render()
        else:
            self.render()

    async def confirm_rfc(self, e):
        """Una discrepancia real no se corrige por similitud sin intervención humana."""
        if self.busy or not self.evaluation or not self.rce:
            self._controls()
            return
        if not self.rfc_confirm.value and self.confirmed_rfc:
            self.pending_hdg = Documento("hdg", self.doc_paths.pop("hdg"), self.hdg)
            self.hdg = None
            self.confirmed_rfc = False
            self.photo = self.match = None
            self.photo_confirm.value = self.photo_confirm.visible = False
            self.photo_status.value = "Fotografía pendiente hasta corroborar nombre y apellidos."
            self.status.value = "Confirmación de identidad retirada; descarga bloqueada."
            self.render()
            return
        if not self.rfc_confirm.value or not self.pending_hdg:
            self._controls()
            return
        pending = self.pending_hdg
        try:
            # Comprobar de nuevo que el caso sigue siendo el de homoclave revisable.
            try:
                verificar_complemento(self.evaluation,"hdg",pending.datos,rce=self.rce)
            except DiscrepanciaRFC:
                pass
            else:
                self._controls()
                return
            verificar_complemento(self.evaluation,"hdg",pending.datos,rce=self.rce,confirmar_rfc=True)
            verificar_complemento(self.evaluation,"rce",self.rce,hdg=pending.datos,confirmar_rfc=True)
        except ValueError:
            self.rfc_confirm.value = False
            self.status.value = "No se pudo confirmar la identidad de los documentos."
            self._controls()
            return
        self.hdg = pending.datos
        self.doc_paths["hdg"] = pending.ruta
        self.pending_hdg = None
        self.confirmed_rfc = True
        self.load_errors = [a for a in self.load_errors if not a.startswith(pending.ruta.name+":")]
        self.status.value = "Identidad corroborada manualmente. Revisa los avisos."
        self.busy = True
        self.photo = self.match = None
        self.photo_confirm.value = self.photo_confirm.visible = False
        try:
            self.render()
            await self._fetch()
        finally:
            self.busy = False
            self.render()

    async def _fetch(self):
        self.photo = self.match = None
        self.photo_confirm.value = self.photo_confirm.visible = False
        self.photo_status.value = "Consultando únicamente nombre y apellidos en el directorio público…"
        self.render()
        try:
            self.photo, self.match, self.photo_status.value = await asyncio.to_thread(buscar_foto, self._datos().personales)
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
            modal=True, title=ui.dialog_heading("Consultar vínculos en Nómina APF", ft.Icons.SEARCH),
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
            modal=True, title=ui.dialog_heading("Revisar cargos públicos de los vínculos"),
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
        self.evaluation = self.evaluation_path = self.photo = self.match = self.template = None
        self._reset_documents()
        self.doc_paths.clear()
        self.load_errors.clear()
        self.template_warnings = []
        self.template_note.value = ""
        self.template_confirm.value = self.template_confirm.visible = False
        self.reset_cargos()
        self.photo_confirm.value = self.photo_confirm.visible = False
        self.status.value = "Selecciona o arrastra los archivos del expediente."
        self.photo_status.value = ""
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
        if any(dst.resolve() == p.resolve() for p in self.doc_paths.values()) or (self.evaluation_path and dst.resolve() == self.evaluation_path.resolve()):
            self.busy = False
            self._controls()
            ui.notice(self.page, "Exportación", "No puedes sobrescribir un archivo del expediente.")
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

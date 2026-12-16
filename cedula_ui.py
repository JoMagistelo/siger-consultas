"""Panel local de evaluación; ninguna carga de archivos al servidor."""
from __future__ import annotations
import asyncio
from pathlib import Path
import flet as ft

import dgec_ui as ui
from cedula import (extraer, mapear, validar_plantilla, exportar, buscar_foto,
                    texto, presente, PERSONALES, TABLAS)


def _tabla(title, rows, headers=None):
    headers = list(headers or dict.fromkeys(k for row in rows for k in row))
    if not rows:
        return ft.Column([ft.Text(title, weight=ft.FontWeight.BOLD, size=12),
                          ft.Text("Sin registros declarados", size=11)], spacing=3)
    widths = [max(115, min(260, 8*len(h)+28)) for h in headers]
    def cell(value, width, header=False):
        return ft.Container(ft.Text(texto(value), size=10, selectable=not header,
            color=ui.WHITE if header else None, weight=ft.FontWeight.BOLD if header else None),
            width=width, padding=6)
    table = [ft.Container(ft.Row([cell(h,w,True) for h,w in zip(headers,widths)],
                                  spacing=0), bgcolor=ui.GREEN, border_radius=3)]
    table.extend(ft.Container(ft.Row([cell(r.get(h), w) for h,w in zip(headers,widths)],
            spacing=0), bgcolor=ui.WHITE if i%2 == 0 else ui.ROW_ALT)
            for i,r in enumerate(rows))
    return ft.Column([ft.Text(f"{title} ({len(rows)})", weight=ft.FontWeight.BOLD, size=12),
        ft.Row([ft.Column(table, spacing=1)], scroll=ft.ScrollMode.AUTO)], spacing=4)


class CedulaPanel:
    def __init__(self, page):
        self.page = page
        self.evaluation = self.template = self.evaluation_path = None
        self.photo = self.match = None
        self.template_warnings = []
        self.busy = False
        self.eval_name = ft.Text("Sin evaluación", size=11, expand=True)
        self.template_name = ft.Text("Sin plantilla", size=11, expand=True)
        self.status = ft.Text("Carga una evaluación y una plantilla de cédula.", size=11)
        self.photo_status = ft.Text("Sin fotografía", size=11)
        self.template_note = ft.Text("", size=11, color=ui.DANGER)
        self.photo_switch = ft.Checkbox(label="Consultar foto pública por nombre al cargar", value=True)
        self.photo_confirm = ft.Checkbox(label="Confirmo que la foto y el registro corresponden al evaluado",
                                         value=False, visible=False, on_change=self.confirm_photo)
        self.template_confirm = ft.Checkbox(label="Confirmo que las secciones existentes de la plantilla son correctas",
                                            value=False, visible=False, on_change=self.confirm_template)
        self.import_eval = ui.button("Cargar evaluación", self.pick_evaluation, icon=ft.Icons.UPLOAD_FILE)
        self.import_template = ft.OutlinedButton(content="Cargar formato de cédula", icon=ft.Icons.UPLOAD_FILE,
                                                 on_click=self.pick_template)
        self.retry_photo = ft.OutlinedButton(content="Consultar fotografía", on_click=self.lookup_photo, disabled=True)
        self.discard_photo = ft.TextButton(content="Descartar fotografía", on_click=self.remove_photo, visible=False)
        self.clear = ft.OutlinedButton(content="Limpiar expediente", on_click=self.clear_all)
        self.download = ui.button("Descargar formato lleno", self.save, icon=ft.Icons.DOWNLOAD, gold=True, disabled=True)
        self.preview = ft.Column([], spacing=9)
        self.metadata = ft.Column([], expand=True, scroll=ft.ScrollMode.AUTO, spacing=10, visible=False)
        self.form = ft.Column([
            ft.Row([self.import_eval, self.eval_name, self.import_template, self.template_name]),
            ft.Row([self.photo_switch, self.retry_photo, self.discard_photo, self.clear, self.download], wrap=True),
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
        self.photo_switch.disabled = self.busy
        self.retry_photo.disabled = self.busy or not self.evaluation
        self.photo_confirm.disabled = self.busy
        self.discard_photo.visible = self.photo is not None
        self.discard_photo.disabled = self.busy
        self.template_confirm.disabled = self.busy
        self.download.disabled = (self.busy or not self.evaluation or not self.template
            or (self.photo is not None and not self.photo_confirm.value)
            or (bool(self.template_warnings) and not self.template_confirm.value))
        self.page.update()

    def _personales(self):
        data = dict(self.evaluation.personales)
        # No reemplazar el puesto declarado; solo completar si el usuario revisó el registro.
        if self.photo_confirm.value and self.match and not presente(data.get("Puesto")):
            data["Puesto"] = self.match.get("despuesto")
        return data

    def _profile(self, data):
        picture = (ft.Image(src=self.photo, width=125, height=155, fit=ft.BoxFit.CONTAIN)
            if self.photo else ft.Container(ft.Text("Sin fotografía", size=11), width=125, height=155,
                bgcolor=ui.CREAM, alignment=ft.Alignment.CENTER))
        fields = [{"Campo": k, "Valor": v} for k,v in data.items()]
        info = [_tabla("Datos personales", fields, ("Campo", "Valor"))]
        if self.match:
            info.append(ft.Text("Registro público confirmado" if self.photo_confirm.value
                else "Coincidencia nominal pendiente de confirmar", size=11, color=ui.GREEN_DARK))
            info.append(_tabla("Directorio público", [
                {"Campo": "No. personal", "Valor": self.match.get("nopersonal")},
                {"Campo": "Nivel", "Valor": self.match.get("cvepres")},
                {"Campo": "Cargo publicado", "Valor": self.match.get("despuesto")}],
                ("Campo", "Valor")))
        return ft.Row([picture, ft.Column(info, expand=True)], vertical_alignment=ft.CrossAxisAlignment.START)

    def render(self):
        self.preview.controls.clear()
        self.metadata.controls.clear()
        if self.evaluation:
            personales = self._personales()
            self.preview.controls.append(self._profile(personales))
            for title, rows in mapear(self.evaluation).items():
                self.preview.controls.append(_tabla(title, rows, TABLAS[title][1]))
            self.metadata.controls.append(self._profile(personales))
            for title, rows in self.evaluation.secciones.items():
                self.metadata.controls.append(_tabla(title, rows))
            if self.evaluation.avisos:
                self.metadata.controls.append(ft.Text("\n".join(self.evaluation.avisos), color=ui.DANGER, size=11))
        self._controls()

    async def _path(self, extensions):
        files = await ft.FilePicker().pick_files(allow_multiple=False,
            file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=extensions)
        return Path(files[0].path) if files and files[0].path else None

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
            if self.photo_switch.value:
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
            self.photo_confirm.visible = self.photo is not None
            if self.match:
                self.photo_status.value += " Cargo publicado: " + texto(self.match.get("despuesto"))
        except Exception:
            self.photo_status.value = "Directorio o fotografía no disponibles. Puedes exportar sin imagen."
        self.render()

    async def lookup_photo(self, e):
        if self.busy or not self.evaluation:
            return
        self.busy = True
        self._controls()
        try:
            await self._fetch()
        finally:
            self.busy = False
            self.render()

    async def remove_photo(self, e):
        if not self.busy:
            self.photo = self.match = None
            self.photo_confirm.value = self.photo_confirm.visible = False
            self.photo_status.value = "Fotografía descartada. La cédula se exportará sin imagen."
            self.render()

    async def confirm_photo(self, e):
        self.render()

    async def confirm_template(self, e):
        self._controls()

    async def clear_all(self, e):
        if self.busy:
            return
        self.evaluation = self.evaluation_path = self.photo = self.match = None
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
            data = replace(self.evaluation, personales=self._personales())
            await asyncio.to_thread(exportar, self.template, dst, data,
                                    self.photo if self.photo_confirm.value else None)
            self.status.value = "Cédula llena guardada correctamente."
            ui.notice(self.page, "Cédula", "Se guardó una copia del formato lleno.")
        except Exception as exc:
            self.status.value = str(exc) if isinstance(exc, ValueError) else "No se pudo guardar la cédula. Verifica que el Excel esté cerrado."
        finally:
            self.busy = False
            self.render()

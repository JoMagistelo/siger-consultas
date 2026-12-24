"""Pruebas sin acceso al portal: estado de vista y controles Flet."""
import asyncio
import queue
import threading
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, AsyncMock, patch

from app_flet import build_workspace, prepare_siger, pending_siger, prepare_nomina, filtered_indices, PAGE_SIZE
from core import aplicar_edicion
from dgec_ui import header, BURGUNDY, BURGUNDY_DARK, BURGUNDY_LIGHT, WHITE, VERSION
from rpc_view import guardar_png_original
from cedula import Evaluacion, mapear
from nomina import Resultado


class FakeWorker:
    def __init__(self, avisos, comandos):
        self.avisos, self.comandos = avisos, comandos
        self.cancelar = threading.Event()
    def start(self):
        pass
    def is_alive(self):
        return True


class TestMigration(unittest.TestCase):
    def test_navegacion_cedula_y_rastreo(self):
        page = Mock()
        workspace, siger, nomina = build_workspace(page, FakeWorker)
        navigation = workspace.controls[0]
        buttons = navigation.content.controls
        self.assertEqual([b.content for b in buttons], ["Llenar cédula", "Rastrear empresas"])
        self.assertEqual(navigation.bgcolor, BURGUNDY_LIGHT)
        self.assertEqual((buttons[0].bgcolor, buttons[0].color), (BURGUNDY, WHITE))
        self.assertEqual((buttons[1].bgcolor, buttons[1].color), (WHITE, BURGUNDY_DARK))
        self.assertEqual(navigation.content.alignment.value, "end")
        self.assertTrue(siger.cedula.control.visible is not False)
        self.assertTrue(siger.cedula.download.disabled)
        self.assertFalse(workspace.controls[2].visible)
        asyncio.run(buttons[1].on_click(None))
        self.assertTrue(workspace.controls[2].visible)
        self.assertFalse(siger.cedula.control.visible)
        self.assertEqual(workspace.controls[2].controls[0].length, 3)
        self.assertEqual((buttons[1].bgcolor, buttons[1].color), (BURGUNDY, WHITE))
        self.assertEqual((buttons[0].bgcolor, buttons[0].color), (WHITE, BURGUNDY_DARK))
        asyncio.run(buttons[0].on_click(None))
        self.assertTrue(siger.cedula.control.visible)
        self.assertFalse(workspace.controls[2].visible)

    def test_partial_names_are_pending_and_sent_to_worker(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.input.value = "JUAN\nJUAN PEREZ\n | PEREZ |"
        siger.start_batch("consultar")
        action, pending = siger.comandos.get_nowait()
        self.assertEqual(action, "consultar")
        self.assertEqual(len(pending), 3)
        self.assertEqual([(r.nombre, r.paterno, r.materno) for _, r in pending],
                         [("JUAN", "", ""), ("JUAN", "PEREZ", ""), ("", "PEREZ", "")])

    def test_cedula_consulta_cargos_agrupa_nombres_y_no_aplica_sin_confirmacion(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        cedula = siger.cedula
        cedula.evaluation = Evaluacion(secciones={
            "Referencias": [{"Nombre": "PERSONA FICTICIA"}, {"Nombre": "Persona Ficticia"}],
            "Hijos": [{"Nombre": "MENOR FICTICIO", "Edad": 8}]})
        cedula.render()
        self.assertFalse(cedula.cargos_lookup.disabled)
        def lote(pending, cancelar, avisos):
            self.assertEqual(pending, [(0, "PERSONA FICTICIA")])
            avisos.put(("fila", (0, Resultado("PERSONA FICTICIA", "ENCONTRADO", 1,
                [{"nombre": "Persona Ficticia", "institution": "INST PRUEBA", "puesto": "PUESTO PRUEBA"}],
                fecha="2026-12-16 12:00:00"))))
            avisos.put(("fin", None))
        with patch("cedula_ui.ejecutar_lote", side_effect=lote) as motor, \
                patch.object(cedula, "review_cargos", new=AsyncMock()) as review:
            asyncio.run(cedula._fetch_cargos())
            motor.assert_called_once()
            review.assert_awaited_once()
        self.assertFalse(cedula.busy)
        self.assertEqual(len(cedula.cargos_revision[1][1]), 1)
        self.assertEqual(len(cedula.cargos_revision[2][1]), 1)
        self.assertIn("Menor", cedula.cargos_revision[0][0])
        self.assertEqual(cedula.cargos, {})
        self.assertNotIn("Puesto actual", mapear(cedula.evaluation)["Vínculos"][0])
        self.assertFalse(cedula.cargos_review.disabled)
        cedula.reset_cargos()
        self.assertEqual(cedula.cargos_revision, {})

    def test_rpc_copia_vinculos_sin_consultar_ni_modificar_originales(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.cedula.evaluation = Evaluacion(secciones={
            "Referencias": [{"Nombre": "Persona Ficticia Prueba"}],
            "Hijos": [{"Nombre": "Menor Ficticio Prueba", "Edad": 8}]})
        siger.input.value = "Otro Nombre Prueba"
        asyncio.run(siger.copy_vinculos(None))
        self.assertEqual(siger.input.value, "Otro Nombre Prueba\nPersona Ficticia Prueba")
        self.assertEqual(len(siger.records), 2)
        self.assertTrue(siger.comandos.empty())
        asyncio.run(siger.copy_vinculos(None))
        self.assertEqual(len(siger.records), 2)

    def test_carga_expediente_multiple_e_identidad(self):
        from cedula_pdf import HDG, RCE
        from expediente import Documento
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        panel = siger.cedula
        ev = Evaluacion(personales={"Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba"})
        hdg = HDG(datos={**ev.personales,"Estado civil":"Soltero (a)"})
        with patch("cedula_ui.clasificar_lote", return_value=({
                "hdg":Documento("hdg",Path("HDG.pdf"),hdg),
                "rce":Documento("rce",Path("RCE.pdf"),RCE(nombre="Persona Ejemplo Prueba")),
                "template":Documento("template",Path("formato.xlsx"),[]),
            }, [])):
            asyncio.run(panel.load_paths(["HDG.pdf","RCE.pdf","formato.xlsx"]))
        self.assertTrue(panel.download.disabled)
        self.assertEqual(panel.download.bgcolor, "#E5E5E5")
        self.assertIn("3 de 4",panel.file_summary.value)
        self.assertEqual(panel.file_cards["hdg"][2].value,"Recibido; falta CSE")
        with patch("cedula_ui.clasificar_lote", return_value=({
                "evaluation":Documento("evaluation",Path("CSE.xlsm"),ev)}, [])), \
             patch("cedula_ui.buscar_foto", return_value=(None,None,"Sin foto")):
            asyncio.run(panel.load_paths(["CSE.xlsm"]))
        self.assertEqual(panel._personales()["Estado civil"], "Soltero (a)")
        self.assertFalse(panel.download.disabled)
        self.assertEqual(panel.file_cards["hdg"][2].value,"Validado")
        # Una nueva CSE no hereda los PDF de otra persona.
        with patch("cedula_ui.clasificar_lote", return_value=({
                "evaluation":Documento("evaluation",Path("otra.xlsm"),Evaluacion())}, [])), \
             patch("cedula_ui.buscar_foto", return_value=(None,None,"Sin foto")):
            asyncio.run(panel.load_paths(["otra.xlsm"]))
        self.assertTrue(panel.download.disabled)
        self.assertIsNone(panel.hdg)
        self.assertIsNone(panel.rce)
        asyncio.run(panel.clear_all(None))
        self.assertIsNone(panel.template)
        self.assertFalse(panel.import_expediente.disabled)
        self.assertTrue(panel.download.disabled)
        self.assertIn("0 de 4",panel.file_summary.value)

    def test_cedula_muestra_aviso_de_cse_incompleta_sin_ocultar_documento(self):
        from cedula_pdf import HDG, RCE
        from expediente import Documento
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        panel = siger.cedula
        ev = Evaluacion(personales={"Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba"},
                        avisos=["Pasivos financieros: 2 declarados y 0 registros con datos."])
        with patch("cedula_ui.clasificar_lote", return_value=({
                "evaluation":Documento("evaluation",Path("CSE.xlsx"),ev),
                "hdg":Documento("hdg",Path("HDG.pdf"),HDG(datos=dict(ev.personales))),
                "rce":Documento("rce",Path("RCE.pdf"),RCE(nombre="Persona Ejemplo Prueba")),
                "template":Documento("template",Path("formato.xlsx"),[]),
            }, [])), patch("cedula_ui.buscar_foto", return_value=(None,None,"Sin foto")):
            asyncio.run(panel.load_paths(["CSE.xlsx","HDG.pdf","RCE.pdf","formato.xlsx"]))
        self.assertIn("4 de 4", panel.file_summary.value)
        self.assertEqual(panel.file_cards["evaluation"][2].value,"Validado con avisos")
        self.assertEqual(panel.file_cards["rce"][2].value,"Validado")
        self.assertIn("Pasivos financieros",panel.file_errors.value)
        self.assertFalse(panel.download.disabled)

    def test_cedula_reintenta_foto_con_nombre_corroborado_en_cargas_separadas(self):
        from cedula_pdf import HDG, RCE
        from expediente import Documento
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        panel = siger.cedula
        ev = Evaluacion(personales={"Nombre(s)":"Prueba","Apellido Paterno":"Persona","Apellido Materno":"Ejemplo"})
        h = HDG(datos={"Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba",
                       "RFC":"EAPP000101ABC"})
        r = RCE(nombre="Ejemplo Prueba Persona",rfc="EAPP000101ABC")
        def load(docs):
            with patch("cedula_ui.clasificar_lote",return_value=(docs,[])):
                asyncio.run(panel.load_paths(["archivo"]))
        with patch("cedula_ui.buscar_foto", return_value=(None,None,"Sin foto")) as lookup:
            load({"evaluation":Documento("evaluation",Path("CSE.xlsx"),ev),
                  "template":Documento("template",Path("formato.xlsx"),[]),
                  "hdg":Documento("hdg",Path("datos.pdf"),h)})
            self.assertTrue(panel.download.disabled)
            self.assertIsNone(panel.hdg)
            self.assertIsNotNone(panel.pending_hdg)
            self.assertIn("falta corroborar",panel.file_cards["hdg"][2].value)
            lookup.assert_not_called()
            load({"rce":Documento("rce",Path("credito.pdf"),r)})
            self.assertIn("4 de 4",panel.file_summary.value)
            self.assertFalse(panel.download.disabled)
            self.assertFalse(panel.load_errors)
            self.assertEqual(panel._personales()["Nombre(s)"],"Persona")
            self.assertEqual(panel._personales()["Apellido Paterno"],"Ejemplo")
            self.assertIn("corrigió la distribución",panel.file_errors.value)
            lookup.assert_called_once()
            sent=lookup.call_args.args[0]
            self.assertEqual([sent[k] for k in ("Nombre(s)","Apellido Paterno","Apellido Materno")],
                             ["Persona","Ejemplo","Prueba"])
            asyncio.run(panel.clear_all(None))
            self.assertIsNone(panel.pending_hdg)

    def test_confirmacion_rfc_se_limita_a_la_pareja_y_puede_retirarse(self):
        from cedula_pdf import HDG, RCE
        from expediente import Documento
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        panel=siger.cedula
        ev=Evaluacion(personales={"Nombre(s)":"Prueba","Apellido Paterno":"Persona","Apellido Materno":"Ejemplo"})
        h=HDG(datos={"Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba",
                     "RFC":"EAPP000101ABC","CURP":"EAPP000101HMCRRR00"})
        r=RCE(nombre="Ejemplo Prueba Persona",rfc="EAPP000101ABX",nacimiento="2000-01-01")
        with patch("cedula_ui.clasificar_lote",return_value=({
                "evaluation":Documento("evaluation",Path("CSE.xlsx"),ev),
                "template":Documento("template",Path("formato.xlsx"),[]),
                "hdg":Documento("hdg",Path("datos.pdf"),h),
                "rce":Documento("rce",Path("credito.pdf"),r)}, [])), \
                patch("cedula_ui.buscar_foto",return_value=(None,None,"Sin foto")) as lookup:
            asyncio.run(panel.load_paths(["CSE.xlsx","datos.pdf","credito.pdf","formato.xlsx"]))
            self.assertTrue(panel.rfc_confirm.visible)
            self.assertTrue(panel.download.disabled)
            self.assertFalse(panel.rfc_confirm.value)
            lookup.assert_not_called()
            panel.rfc_confirm.value=True
            asyncio.run(panel.confirm_rfc(None))
            self.assertTrue(panel.confirmed_rfc)
            self.assertFalse(panel.download.disabled)
            self.assertEqual(panel._personales()["RFC"],h.datos["RFC"])
            self.assertIn("confirmada manualmente",panel.file_errors.value)
            self.assertEqual(lookup.call_args.args[0]["Nombre(s)"],"Persona")
            # Una plantilla nueva no invalida una confirmación de la misma pareja.
            with patch("cedula_ui.clasificar_lote",return_value=({
                    "template":Documento("template",Path("otra.xlsx"),[])}, [])):
                asyncio.run(panel.load_paths(["otra.xlsx"]))
            self.assertTrue(panel.confirmed_rfc)
            self.assertFalse(panel.download.disabled)
            panel.rfc_confirm.value=False
            asyncio.run(panel.confirm_rfc(None))
            self.assertFalse(panel.confirmed_rfc)
            self.assertTrue(panel.download.disabled)
            self.assertIsNotNone(panel.pending_hdg)
            self.assertIsNone(panel.hdg)
            asyncio.run(panel.clear_all(None))
            self.assertFalse(panel.rfc_confirm.visible)

    def test_curp_elegir_fuente_activa_descarga_y_exporta_valor(self):
        from cedula_pdf import HDG, RCE
        from expediente import Documento
        from test_cedula import plantilla_sintetica
        from openpyxl import load_workbook
        from openpyxl.utils.cell import range_boundaries
        from cedula import PERSONALES
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        panel = siger.cedula
        e = {"Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba",
             "RFC":"EAPP000101ABC","CURP":"EAPP000101HMCRRR00"}
        ev = Evaluacion(personales=e)
        h = HDG(datos={**e,"CURP":"EAPP000101HMCRRRO0"})
        r = RCE(nombre="Ejemplo Prueba Persona",rfc=e["RFC"])
        with tempfile.TemporaryDirectory() as tmp, patch("cedula_ui.buscar_foto",return_value=(None,None,"Sin foto")) as lookup:
            template = Path(tmp)/"formato.xlsx"
            plantilla_sintetica(template)
            docs = {"evaluation":Documento("evaluation",Path("CSE.xlsx"),ev),
                    "template":Documento("template",template,[]),
                    "hdg":Documento("hdg",Path("datos.pdf"),h),
                    "rce":Documento("rce",Path("credito.pdf"),r)}
            with patch("cedula_ui.clasificar_lote",return_value=(docs,[])):
                asyncio.run(panel.load_paths(["archivo"]))
            self.assertTrue(panel.curp_select.visible)
            self.assertIsNone(panel.curp_select.value)
            self.assertTrue(panel.download.disabled)
            self.assertIn("selecciona el CURP",panel.file_cards["hdg"][2].value)
            self.assertEqual([o.key for o in panel.curp_select.options],["CSE","HDG"])
            for source, wanted in (("CSE",e["CURP"]),("HDG",h.datos["CURP"])):
                panel.curp_select.value = source
                asyncio.run(panel.choose_curp(None))
                self.assertFalse(panel.download.disabled)
                self.assertIn("4 de 4",panel.file_summary.value)
                self.assertEqual(panel._personales()["CURP"],wanted)
                self.assertTrue(panel.curp_select.visible)
                self.assertEqual(panel.curp_select.value,source)
                dst = Path(tmp)/(source+".xlsx")
                with patch("cedula_ui.ft.FilePicker") as picker, patch("cedula_ui.ui.notice"):
                    picker.return_value.save_file = AsyncMock(return_value=str(dst))
                    asyncio.run(panel.save(None))
                self.assertTrue(dst.exists(),panel.status.value)
                w = load_workbook(dst,data_only=True)
                try:
                    sh = next(s for s in w if "DatosGen" in s.tables)
                    col,row,_,_ = range_boundaries(sh.tables["DatosGen"].ref)
                    self.assertEqual(sh.cell(row+1+PERSONALES.index("CURP"),col).value,wanted)
                finally:
                    w.close()
            lookup.assert_called_once()
            with patch("cedula_ui.clasificar_lote",return_value=({"template":docs["template"]},[])):
                asyncio.run(panel.load_paths(["formato.xlsx"]))
            self.assertEqual(panel.curp_elegida,"HDG")
            self.assertFalse(panel.download.disabled)
            asyncio.run(panel.clear_all(None))
            self.assertIsNone(panel.curp_elegida)
            self.assertFalse(panel.curp_select.visible)
            self.assertTrue(panel.download.disabled)

    def test_selector_multiple_y_arrastre_misma_ruta(self):
        from types import SimpleNamespace
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        panel=siger.cedula
        with patch("cedula_ui.ft.FilePicker") as pick, patch.object(panel,"load_paths",new=AsyncMock()) as load:
            pick.return_value.pick_files=AsyncMock(return_value=[SimpleNamespace(path="a.pdf"), SimpleNamespace(path="b.xlsx")])
            asyncio.run(panel.pick_expediente(None))
            self.assertTrue(pick.return_value.pick_files.call_args.kwargs["allow_multiple"])
            load.assert_awaited_once_with(["a.pdf","b.xlsx"])

    def test_cedula_muestra_perfil_horizontal_y_una_tabla_por_selector(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        panel = siger.cedula
        panel.evaluation = Evaluacion(personales={"Nombre(s)": "PERSONA FICTICIA"},
            secciones={"Identificación": [{"Nombre(s)": "PERSONA FICTICIA"}],
                       "Referencias": [{"Nombre": "REFERENCIA FICTICIA"}],
                       "Activos financieros": [{"Tipo": "Nómina", "Saldo final": 1240.5}],
                       "Vehículos": [{"Marca": "MARCA FICTICIA"}]})
        panel.match = {"nombre": "PERSONA", "paterno": "FICTICIA", "nopersonal": "00000001",
                       "cvepres": "NIVEL", "despuesto": "CARGO FICTICIO"}
        panel.render()
        self.assertEqual(panel.form_section.value, "Vínculos")
        self.assertEqual([o.key for o in panel.meta_section.options],
                         ["Identificación", "Referencias", "Activos y pasivos financieros", "Vehículos"])
        self.assertTrue(panel.cargos_panel.visible)
        self.assertIn("Vínculos", panel.form_table.content.controls[0].value)
        self.assertEqual(len(panel.form_section.options), 4)
        info = panel.form_profile.content.content.controls[1].controls
        profile_rows = info[0].controls[1].controls[0].controls
        self.assertEqual(len(profile_rows), 2)  # encabezados y una fila horizontal
        self.assertIn("Directorio público", info[-1].controls[0].value)
        panel.form_section.value = "Cuentas Bancarias"
        asyncio.run(panel.form_section.on_select(None))
        self.assertFalse(panel.cargos_panel.visible)
        self.assertIn("Cuentas Bancarias", panel.form_table.content.controls[0].value)
        panel.meta_section.value = "Vehículos"
        asyncio.run(panel.meta_section.on_select(None))
        self.assertIn("Vehículos", panel.meta_table.content.controls[0].value)
        self.assertEqual(panel.form_section.value, "Cuentas Bancarias")
        self.assertFalse(hasattr(panel, "retry_photo"))
        self.assertFalse(hasattr(panel, "discard_photo"))
        panel.template = "formato.xlsx"
        panel.photo = b"test-photo"
        panel.photo_confirm.value = False
        panel._controls()
        self.assertTrue(panel.download.disabled)  # faltan HDG y RCE
        from cedula_pdf import HDG, RCE
        panel.hdg, panel.rce = HDG(), RCE()
        panel._controls()
        self.assertFalse(panel.download.disabled)  # foto sigue siendo opcional

    def test_cedula_foto_encontrada_se_incluye_sin_activar_casilla_manualmente(self):
        from io import BytesIO
        from PIL import Image
        from openpyxl import load_workbook
        from test_cedula import plantilla_sintetica
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        panel = siger.cedula
        panel.evaluation = Evaluacion(personales={"Nombre(s)": "PERSONA FICTICIA"})
        picture = BytesIO()
        Image.new("RGB", (200, 300), "red").save(picture, "PNG")
        match = {"nombre": "PERSONA", "paterno": "FICTICIA", "materno": "PRUEBA",
                 "nopersonal": "00000001", "despuesto": "CARGO FICTICIO"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            panel.evaluation_path = root / "source.xlsx"
            panel.template = root / "plantilla.xlsx"
            from cedula_pdf import HDG, RCE
            panel.hdg, panel.rce = HDG(), RCE()
            plantilla_sintetica(panel.template)
            with patch("cedula_ui.buscar_foto", return_value=(picture.getvalue(), match, "Encontrada")):
                asyncio.run(panel._fetch())
            self.assertTrue(panel.photo_confirm.value)
            self.assertTrue(panel.photo_confirm.visible)
            out = root / "con_foto.xlsx"
            with patch("cedula_ui.ft.FilePicker") as picker, patch("cedula_ui.ui.notice"):
                picker.return_value.save_file = AsyncMock(return_value=str(out))
                asyncio.run(panel.save(None))
            wb = load_workbook(out)
            try:
                self.assertEqual(len(wb["Datos Identificados"]._images), 1)
            finally:
                wb.close()
            panel.photo_confirm.value = False
            asyncio.run(panel.confirm_photo(None))
            out = root / "sin_foto.xlsx"
            with patch("cedula_ui.ft.FilePicker") as picker, patch("cedula_ui.ui.notice"):
                picker.return_value.save_file = AsyncMock(return_value=str(out))
                asyncio.run(panel.save(None))
            wb = load_workbook(out)
            try:
                self.assertEqual(len(wb["Datos Identificados"]._images), 0)
            finally:
                wb.close()

    def test_criteria_preserved(self):
        records = prepare_siger("NOMBRE FICTICIO PRUEBA\n | PRUEBA | ", "PERSONA", [])
        aplicar_edicion(records[0], "materno", "")
        records[1].estado = "SIN RESULTADOS"
        refreshed = prepare_siger("NOMBRE FICTICIO PRUEBA\n | PRUEBA | ", "PERSONA", records)
        self.assertEqual(refreshed[0].materno, "")
        self.assertEqual(len(pending_siger(refreshed)), 1)

    def test_nomina_normalization(self):
        records = prepare_nomina("NÓMBRE PRUEBA\nNOMBRE PRUEBA", [])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].consulta, "NOMBRE PRUEBA")

    def test_ui_and_event_contract(self):
        page = Mock()
        workspace, siger, nomina = build_workspace(page, FakeWorker)
        self.assertTrue(workspace.expand)
        self.assertTrue(siger.import_button.disabled)
        self.assertTrue(nomina.import_button.disabled)
        self.assertEqual(len(header("Prueba", lambda e: None)), 3)
        siger.input.value = "NOMBRE FICTICIO PRUEBA"
        siger.start_batch("consultar")
        action, pending = siger.comandos.get_nowait()
        self.assertEqual(action, "consultar")
        self.assertEqual(len(pending), 1)
        self.assertTrue(siger.input.disabled)
        self.assertFalse(nomina.input.disabled)
        siger.avisos.put(("trabajando", {"indice": 0}))
        siger.avisos.put(("fila", {"indice": 0, "estado": "ENCONTRADO", "cantidad": 2, "mensaje": "Prueba"}))
        siger.avisos.put(("fin", {}))
        siger.drain()
        self.assertEqual(siger.records[0].registros, 2)
        self.assertFalse(siger.running)
        self.assertEqual(siger.progress.value, 1)
        self.assertFalse(siger.export.disabled)
        self.assertEqual(len(nomina.records), 0)

    def test_pagination(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.input.value = "\n".join(f"NOMBRE PRUEBA {i}" for i in range(PAGE_SIZE + 5))
        siger.prepare()
        siger.refresh(update=False)
        self.assertEqual(len(siger.body.controls), PAGE_SIZE)
        siger.offset = PAGE_SIZE
        siger.refresh(update=False)
        self.assertEqual(len(siger.body.controls), 5)


    def test_filters_toggle_empty_and_preserve_source_indices(self):
        page = Mock()
        _, siger, _ = build_workspace(page, FakeWorker)
        siger.input.value = "NOMBRE FICTICIO UNO\nNOMBRE FICTICIO DOS\nNOMBRE FICTICIO TRES\nNOMBRE FICTICIO CUATRO"
        siger.prepare()
        siger.records[1].estado = "ENCONTRADO"
        siger.records[1].registros = 3
        siger.records[2].estado = "SIN RESULTADOS"
        siger.records[3].estado = "CONSULTANDO"
        self.assertEqual(filtered_indices(siger.records, 1), [1])
        self.assertEqual(filtered_indices(siger.records, 4), [0, 3])
        asyncio.run(siger.toggle_filter(1, None))
        self.assertEqual(siger.active_filter, 1)
        self.assertEqual(siger.metric_cards[1].border.top.color, BURGUNDY)
        self.assertEqual(siger.range.value, "1–1 de 1")
        self.assertEqual(len(siger.records), 4)
        asyncio.run(siger.toggle_filter(1, None))
        self.assertIsNone(siger.active_filter)
        self.assertEqual(siger.range.value, "1–4 de 4")
        asyncio.run(siger.toggle_filter(3, None))
        self.assertEqual(siger.range.value, "0 registros")
        self.assertTrue(siger.previous.disabled)
        self.assertTrue(siger.next.disabled)
        self.assertEqual(filtered_indices(siger.records, 3), [])
        self.assertEqual(siger.values[0].value, "4")
        asyncio.run(siger.toggle_filter(3, None))
        self.assertEqual(siger.range.value, "1–4 de 4")

    def test_filter_refreshes_during_batch_and_details_use_original_index(self):
        page = Mock()
        _, siger, _ = build_workspace(page, FakeWorker)
        siger.input.value = "PERSONA FICTICIA UNO\nPERSONA FICTICIA DOS"
        siger.start_batch("consultar")
        asyncio.run(siger.toggle_filter(1, None))
        self.assertEqual(siger.range.value, "0 registros")
        siger.avisos.put(("fila", {"indice": 1, "estado": "ENCONTRADO", "cantidad": 2, "mensaje": "Prueba"}))
        siger.drain()
        self.assertEqual(siger.range.value, "1–1 de 1")
        asyncio.run(siger.details(1, None))
        dialog = page.show_dialog.call_args.args[0]
        self.assertIn("PERSONA FICTICIA DOS", dialog.content.controls[0].value)
        self.assertEqual(len(siger.records), 2)

    def test_nomina_filter_and_rpc_connection_indicator(self):
        _, siger, nomina = build_workspace(Mock(), FakeWorker)
        nomina.input.value = "PERSONA UNO\nPERSONA DOS"
        nomina.prepare()
        nomina.records[0].estado = "ERROR"
        asyncio.run(nomina.toggle_filter(3, None))
        self.assertEqual(nomina.range.value, "1–1 de 1")
        self.assertIsNone(siger.active_filter)
        for status, color, connected in (("ACTIVA", "#22C55E", True),
                                         ("ESPERANDO", "#F59E0B", False),
                                         ("DESCONECTADA", "#9CA3AF", False)):
            siger.avisos.put(("estado", {"valor": status}))
            siger.drain()
            self.assertEqual(siger.session_light.bgcolor, color)
            self.assertEqual(siger.connected, connected)
        self.assertEqual(VERSION, "1.4.0")

    def test_filtered_pagination(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.input.value = "\n".join(f"NOMBRE PRUEBA {i}" for i in range(PAGE_SIZE * 2 + 5))
        siger.prepare()
        for i, record in enumerate(siger.records):
            record.estado = "ENCONTRADO" if i % 2 == 0 else "SIN RESULTADOS"
        asyncio.run(siger.toggle_filter(1, None))
        self.assertEqual(len(siger.body.controls), PAGE_SIZE)
        asyncio.run(siger.next_page(None))
        self.assertEqual(len(siger.body.controls), 3)
        asyncio.run(siger.toggle_filter(1, None))
        self.assertEqual(siger.offset, 0)


    def test_nomina_worker_events_preserve_independent_state(self):
        from nomina import Resultado
        page = Mock()
        _, siger, nomina = build_workspace(page, FakeWorker)
        nomina.input.value = "PERSONA FICTICIA\nOTRA PERSONA"
        nomina.prepare()
        nomina.begin(2)
        nomina.avisos.put(("trabajando", 0))
        nomina.avisos.put(("fase", "Esperando formulario de búsqueda…"))
        nomina.drain()
        self.assertEqual(nomina.status.value, "Esperando formulario de búsqueda…")
        self.assertEqual(nomina.records[0].estado, "CONSULTANDO")
        self.assertFalse(siger.running)
        nomina.avisos.put(("fila", (0, Resultado("PERSONA FICTICIA", "ENCONTRADO", 1,
                                             [{"nombre": "PERSONA FICTICIA"}]))))
        nomina.avisos.put(("trabajando", 1))
        nomina.avisos.put(("fase", "Esperando respuesta del servicio de Nómina"))
        nomina.drain()
        self.assertEqual(nomina.batch_done, 1)
        self.assertEqual(nomina.records[0].total, 1)
        self.assertTrue(nomina.running)
        nomina.cancelar.set()
        nomina.avisos.put(("fin", None))
        nomina.drain()
        self.assertFalse(nomina.running)
        self.assertEqual(nomina.records[1].estado, "PENDIENTE")
        self.assertEqual(nomina.progress.value, 0.5)

    def test_rpc_toolbar_does_not_force_dropdown_height(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        self.assertIsNone(siger.tipo.height)
        self.assertIs(siger.toolbar.controls[0], siger.tipo)
        self.assertGreaterEqual(siger.toolbar.spacing, 8)


    def test_rpc_details_flow_and_cache(self):
        page = Mock()
        _, siger, _ = build_workspace(page, FakeWorker)
        siger.connected = True
        siger.input.value = "PERSONA FICTICIA PRUEBA"
        siger.prepare()
        siger.records[0].estado = "ENCONTRADO"
        siger.records[0].registros = 1
        empresa = {"fme": "001", "razon": "EMPRESA FICTICIA", "oficina": "OFICINA", "pagina": 1}
        siger.avisos.put(("rpc_precargado", {"criterios": siger.records[0].criterios(),
                         "detalle": {"empresas": [empresa], "evidencias": [], "total": 1}}))
        siger.drain()
        asyncio.run(siger.details(0, None))
        self.assertTrue(siger.comandos.empty())
        self.assertFalse(siger.rpc.busy)
        self.assertEqual(siger.rpc.view, "empresas")
        asyncio.run(siger.rpc.choose(empresa, None))
        asyncio.run(siger.rpc.review_company(None))
        action, datos = siger.comandos.get_nowait()
        self.assertEqual(action, "rpc_revisar")
        self.assertEqual(datos["empresa"]["fme"], "001")
        siger.avisos.put(("rpc_parcial", {"solicitud": datos["solicitud"],
                         "detalle": {"estado": "PUBLICA", "datos": {"FME": "001"},
                                     "socios": [], "socios_estado": "CARGANDO", "mensaje": ""}}))
        siger.drain()
        self.assertTrue(siger.rpc.busy)
        self.assertEqual(siger.rpc.view, "ficha")
        self.assertEqual(siger.rpc.ficha["datos"]["FME"], "001")
        siger.avisos.put(("rpc_resultado", {"solicitud": datos["solicitud"], "accion": action,
                         "detalle": {"estado": "PUBLICA", "datos": {"FME": "001"},
                                     "socios": [{"nombre": "SOCIO FICTICIO", "paterno": "PRUEBA",
                                                 "materno": "", "rfc": "", "estatus": "Activo"}],
                                     "socios_estado": "COMPLETA", "mensaje": ""}}))
        siger.drain()
        self.assertEqual(siger.rpc.view, "ficha")
        asyncio.run(siger.rpc.show_partners(None))
        self.assertEqual(siger.rpc.socios_count.value, "1 de 1 registros")
        siger.rpc.fill_socios("NO EXISTE")
        self.assertEqual(siger.rpc.socios_count.value, "0 de 1 registros")
        asyncio.run(siger.rpc.back(None))
        asyncio.run(siger.rpc.review_company(None))
        self.assertEqual(siger.rpc.view, "ficha")
        self.assertTrue(siger.comandos.empty())

    def test_rpc_modal_sin_cache_no_reconsulta_automaticamente(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.connected = True
        siger.input.value = "PERSONA FICTICIA PRUEBA"
        siger.prepare()
        siger.records[0].estado = "ENCONTRADO"
        siger.records[0].registros = 57
        asyncio.run(siger.details(0, None))
        self.assertTrue(siger.comandos.empty())
        self.assertFalse(siger.rpc.busy)
        self.assertIsNone(siger.rpc.lista)
        asyncio.run(siger.rpc.update_list(None))
        action, _ = siger.comandos.get_nowait()
        self.assertEqual(action, "rpc_listar")

    def test_consultar_lista_precarga_desde_el_inicio(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.input.value = "PERSONA FICTICIA PRUEBA"
        asyncio.run(siger.start_serial(None))
        accion, lote = siger.comandos.get_nowait()
        self.assertEqual(accion, "consultar_con_detalles")
        self.assertEqual(len(lote["pendientes"]), 1)
        self.assertEqual(lote["limite"], 9)

    def test_rpc_fichas_locales_durante_lote_y_sin_chrome(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.input.value = "PERSONA FICTICIA PRUEBA"
        siger.prepare()
        registro = siger.records[0]
        criterio = registro.criterios()
        empresa = {"fme": "001", "razon": "EMPRESA FICTICIA", "oficina": "OFICINA", "pagina": 1}
        siger.begin(1)
        siger.avisos.put(("rpc_precargado", {"criterios": criterio,
                         "detalle": {"empresas": [empresa], "evidencias": [], "total": 1}}))
        siger.avisos.put(("fila", {"indice": 0, "estado": "ENCONTRADO", "cantidad": 1, "mensaje": ""}))
        siger.drain()
        asyncio.run(siger.details(0, None))
        asyncio.run(siger.rpc.choose(empresa, None))
        asyncio.run(siger.rpc.review_company(None))
        self.assertEqual(siger.rpc.view, "pendiente")
        self.assertTrue(siger.comandos.empty())
        parcial = {"estado": "PUBLICA", "datos": {"FME": "001"},
                   "socios": [{"nombre": "SOCIO FICTICIO", "paterno": "PRUEBA",
                               "materno": "", "rfc": "", "estatus": "Activo"}],
                   "socios_estado": "CARGANDO", "socios_total": 2, "mensaje": ""}
        siger.avisos.put(("rpc_ficha_auto", {"criterios": criterio, "empresa": empresa, "detalle": parcial}))
        siger.drain()
        self.assertEqual(siger.rpc.view, "ficha")
        asyncio.run(siger.rpc.show_partners(None))
        self.assertIn("2 anunciados", siger.rpc.socios_count.value)
        completo = dict(parcial, socios=parcial["socios"] * 2, socios_estado="COMPLETA")
        siger.avisos.put(("rpc_ficha_auto", {"criterios": criterio, "empresa": empresa, "detalle": completo}))
        siger.avisos.put(("fin", {}))
        siger.drain()
        self.assertFalse(siger.running)
        self.assertEqual(siger.rpc.socios_count.value, "2 de 2 registros")
        self.assertEqual(siger.rpc.resumen(registro), "1/1 fichas")
        siger.connected = False
        asyncio.run(siger.rpc.back(None))
        asyncio.run(siger.rpc.review_company(None))
        self.assertEqual(siger.rpc.view, "ficha")
        self.assertTrue(siger.comandos.empty())

    def test_rpc_umbral_configurable(self):
        for valor, esperado in (("0", 0), ("5", 5), ("9", 9), ("20", 9), ("all", 9)):
            _, siger, _ = build_workspace(Mock(), FakeWorker)
            siger.input.value = "PERSONA FICTICIA PRUEBA"
            siger.extraccion.value = valor
            asyncio.run(siger.start_serial(None))
            _, datos = siger.comandos.get_nowait()
            self.assertEqual(datos["limite"], esperado)

    def test_socios_locales_paginados_y_filtrados_sin_red(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.input.value = "PERSONA FICTICIA PRUEBA"
        siger.prepare()
        registro = siger.records[0]
        registro.estado = "ENCONTRADO"
        registro.registros = 1
        empresa = {"fme": "001", "razon": "EMPRESA FICTICIA", "oficina": "OFICINA", "pagina": 1}
        siger.rpc.precargar(registro.criterios(), detalle={"empresas": [empresa], "evidencias": [], "total": 1})
        socios = [{"nombre": f"SOCIO FICTICIO {i:03d}", "paterno": "PRUEBA"} for i in range(205)]
        siger.rpc.guardar_ficha(registro.criterios(), empresa,
                              {"estado": "PUBLICA", "datos": {"FME": "001"}, "socios": socios,
                               "socios_estado": "COMPLETA", "mensaje": ""})
        asyncio.run(siger.details(0, None))
        asyncio.run(siger.rpc.choose(empresa, None))
        asyncio.run(siger.rpc.show_local_partners(None))
        self.assertEqual(len(siger.rpc.rows.controls), 100)
        asyncio.run(siger.rpc.move_socios(1, None))
        self.assertIn("101–200", siger.rpc.socios_count.value)
        asyncio.run(siger.rpc.move_socios(1, None))
        self.assertEqual(len(siger.rpc.rows.controls), 5)
        siger.rpc.search.value = "204"
        asyncio.run(siger.rpc.search_socios(None))
        self.assertEqual(siger.rpc.socios_count.value, "1 de 205 registros")
        self.assertTrue(siger.comandos.empty())

    def test_rpc_sin_beta_y_extraccion_completa_predeterminada(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        self.assertEqual(siger.extraccion.value, "9")
        self.assertEqual(siger.extraccion.options[0].text, "Auto: menos de 10 empresas")
        self.assertFalse(hasattr(siger, "parallel"))
        self.assertIs(siger.actions.controls[1], siger.extraccion)
        self.assertIsNone(siger.tipo.height)
        self.assertIsNone(siger.extraccion.height)

    def test_rpc_evidencia_local_copia_y_descarga(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.input.value = "PERSONA FICTICIA PRUEBA"
        siger.prepare()
        registro = siger.records[0]
        registro.estado = "ENCONTRADO"
        registro.registros = 1
        empresa = {"fme": "001", "razon": "EMPRESA FICTICIA", "oficina": "OFICINA", "pagina": 2}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            png1, png2 = root / "01.png", root / "02.png"
            png1.write_bytes(b"PNG_FICTICIO_1")
            png2.write_bytes(b"PNG_FICTICIO_2")
            siger.rpc.precargar(registro.criterios(), detalle={"empresas": [empresa],
                                 "evidencias": [str(png1), str(png2)], "total": 1})
            asyncio.run(siger.details(0, None))
            asyncio.run(siger.rpc.choose(empresa, None))
            self.assertEqual(siger.rpc.review.content, "Ver detalle de la empresa")
            asyncio.run(siger.rpc.show_evidences(None))
            self.assertEqual(siger.rpc.evidence_index, 1)
            with patch("rpc_view.copiar_png_windows") as copiar, patch("rpc_view.ui.notice"):
                asyncio.run(siger.rpc.copy_evidence(None))
                copiar.assert_called_once_with(png2)
            destino = root / "guardada"
            with patch("rpc_view.ft.FilePicker") as picker, patch("rpc_view.ui.notice"):
                picker.return_value.save_file = AsyncMock(return_value=str(destino))
                asyncio.run(siger.rpc.download_evidence(None))
            self.assertEqual(destino.with_suffix(".png").read_bytes(), png2.read_bytes())
            guardar_png_original(png2, png2)
            self.assertEqual(png2.read_bytes(), b"PNG_FICTICIO_2")
            self.assertTrue(siger.comandos.empty())

    def test_rpc_restringida_resaltada(self):
        import flet as ft
        from rpc_view import RpcView
        celda = RpcView.celda_disponibilidad({"estado": "RESTRINGIDA"})
        self.assertEqual(celda.content.value, "Restringida")
        self.assertEqual(celda.content.weight, ft.FontWeight.BOLD)
        self.assertEqual(celda.content.color, "#956521")


if __name__ == "__main__":
    unittest.main()


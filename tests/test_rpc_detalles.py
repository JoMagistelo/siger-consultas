"""Regresión RPC con registros sintéticos, sin sesión real ni tráfico de red."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core import preparar
from rpc_detalles import (TABLA, SOCIOS, RpcError, buscar, leer_paginador, convertir_filas,
                          recorrer, revisar, listar, vista_coincide, PAGO, REVISAR,
                          extraccion_automatica, listado_automatico, listar_si_permitido, precargar_fichas, capturar_evidencia)

EMP_HEADER = ["", "FME", "Nombre/Razón Social", "Oficina Registral"]
SOC_HEADER = ["Estatus", "Nacionalidad", "Nombre", "Apellido paterno", "Apellido materno",
              "RFC", "CURP", "Serie", "Fecha de constitución", "Fecha de nacimiento",
              "Acciones", "Total", "Valor"]


class RpcTests(unittest.TestCase):
    def test_busqueda_parcial_limpia_apellidos_de_consulta_anterior(self):
        for entrada, paterno in (("JUAN", ""), ("JUAN PEREZ", "PEREZ"), (" | PEREZ | ", "PEREZ")):
            with self.subTest(entrada=entrada):
                frame = MagicMock()
                response = frame.page.expect_response.return_value.__enter__.return_value.value
                response.status = 200
                controles = {}
                def control_por_id(_, ident):
                    if ident not in controles:
                        campo = MagicMock()
                        campo.input_value.return_value = "CRITERIO ANTERIOR"
                        controles[ident] = campo
                    return controles[ident]
                with patch("rpc_detalles.validar_origen"), \
                     patch("rpc_detalles.visible", return_value=False), \
                     patch("rpc_detalles.por_id", side_effect=control_por_id), \
                     patch("rpc_detalles.busqueda_nativa", return_value=True), \
                     patch("rpc_detalles.analizar_xml", return_value=(0, None)), \
                     patch("rpc_detalles.esperar"):
                    criterio = preparar(entrada, "PERSONA").criterios()
                    self.assertEqual(buscar(frame, criterio, threading.Event(), lambda _: None), 0)
                controles["formValores:nombre"].fill.assert_called_once_with(
                    criterio["nombre"], timeout=8000)
                controles["formValores:apellido_paterno"].fill.assert_called_once_with(
                    paterno, timeout=8000)
                controles["formValores:apellido_materno"].fill.assert_called_once_with("", timeout=8000)

    def test_paginador_y_cero_confirmado(self):
        self.assertEqual(leer_paginador("Página 2 de 6 (57 registros)"), (2, 6, 57))
        self.assertEqual(convertir_filas({"header": EMP_HEADER, "rows": [["Sin registros"]]}, TABLA, 0), [])
        with self.assertRaises(RpcError):
            leer_paginador("Sesión no disponible")
        with self.assertRaises(RpcError):
            convertir_filas({"header": EMP_HEADER, "rows": []}, TABLA, 1)

    def test_empresas_columnas_y_folio_como_texto(self):
        data = {"header": EMP_HEADER, "rows": [["", "00001", "EMPRESA PRUEBA", "OFICINA PRUEBA"]]}
        self.assertEqual(convertir_filas(data, TABLA, 1),
                         [{"fme": "00001", "razon": "EMPRESA PRUEBA", "oficina": "OFICINA PRUEBA"}])
        data["header"] = ["", "FME", "Oficina Registral", "Nombre/Razón Social"]
        with self.assertRaises(RpcError):
            convertir_filas(data, TABLA, 1)

    def test_socios_rfc_vacio_y_exclusion_campos(self):
        data = {"header": SOC_HEADER, "rows": [["Activo", "Mexicana", "SOCIO FICTICIO",
                 "PRUEBA", "UNO", "", "CURP_FICTICIA", "A", "", "NACIMIENTO_FICTICIO", "1", "100", "100"]]}
        socio = convertir_filas(data, SOCIOS, 1)[0]
        self.assertEqual(socio["nombre"], "SOCIO FICTICIO")
        self.assertEqual(socio["rfc"], "")
        self.assertNotIn("CURP_FICTICIA", str(socio))
        self.assertNotIn("NACIMIENTO_FICTICIO", str(socio))

    def test_paginacion_completa_y_evidencias(self):
        frame = MagicMock()
        d1 = {"header": EMP_HEADER, "rows": [["", "1", "EMPRESA A", "OFICINA"]]}
        d2 = {"header": EMP_HEADER, "rows": [["", "2", "EMPRESA B", "OFICINA"]]}
        with tempfile.TemporaryDirectory() as tmp, \
             patch("rpc_detalles.leer_tabla", return_value=((1, 2, 2), d1)), \
             patch("rpc_detalles.siguiente", return_value=((2, 2, 2), d2)), \
             patch("rpc_detalles.validar_origen"):
            filas, evidencias = recorrer(frame, TABLA, threading.Event(), lambda _: None, Path(tmp))
        self.assertEqual([r["pagina"] for r in filas], [1, 2])
        self.assertEqual(len(evidencias), 2)
        self.assertEqual(frame.page.screenshot.call_count, 2)
        frame.locator.return_value.screenshot.assert_not_called()

    def test_pagina_repetida_no_se_reporta_completa(self):
        frame = MagicMock()
        d = {"header": EMP_HEADER, "rows": [["", "1", "EMPRESA A", "OFICINA"]]}
        with patch("rpc_detalles.leer_tabla", return_value=((1, 2, 2), d)), \
             patch("rpc_detalles.siguiente", return_value=((2, 2, 2), d)):
            with self.assertRaisesRegex(RpcError, "repitió"):
                recorrer(frame, TABLA, threading.Event(), lambda _: None)

    def test_pago_no_se_pulsa(self):
        frame = MagicMock()
        empresa = {"fme": "1", "razon": "EMPRESA PRUEBA", "oficina": "OFICINA", "pagina": 1}
        with patch("rpc_detalles.buscar"), patch("rpc_detalles.seleccionar"), \
             patch("rpc_detalles.visible", side_effect=lambda _, k: k == PAGO):
            resultado = revisar(frame, {}, empresa, threading.Event(), lambda _: None)
        self.assertEqual(resultado["estado"], "RESTRINGIDA")
        self.assertEqual(resultado["socios"], [])
        frame.locator.assert_not_called()

    def test_cancelacion_no_lee_mas_paginas(self):
        cancelar = threading.Event()
        cancelar.set()
        with patch("rpc_detalles.leer_tabla", return_value=((1, 1, 0), {"header": EMP_HEADER, "rows": []})):
            with self.assertRaises(RpcError):
                recorrer(MagicMock(), TABLA, cancelar, lambda _: None)


    def test_listar_con_cantidad_no_repite_busqueda(self):
        frame = MagicMock()
        filas = [{"fme": "1", "razon": "EMPRESA", "oficina": "OFICINA", "pagina": 1}]
        with patch("rpc_detalles.buscar") as buscar, \
             patch("rpc_detalles.carpeta_evidencias"), \
             patch("rpc_detalles.recorrer", return_value=(filas, ["captura.png"])):
            lista = listar(frame, {}, threading.Event(), lambda _: None, cantidad=1)
        buscar.assert_not_called()
        self.assertEqual(lista["empresas"], filas)

    def test_revisar_vista_activa_no_repite_busqueda(self):
        frame = MagicMock()
        empresa = {"fme": "1", "razon": "EMPRESA PRUEBA", "oficina": "OFICINA", "pagina": 1}
        with patch("rpc_detalles.buscar") as buscar, patch("rpc_detalles.seleccionar") as seleccionar, \
             patch("rpc_detalles.visible", side_effect=lambda _, k: k == PAGO):
            resultado = revisar(frame, {}, empresa, threading.Event(), lambda _: None, reutilizar=True)
        buscar.assert_not_called()
        seleccionar.assert_called_once()
        self.assertEqual(resultado["estado"], "RESTRINGIDA")

    def test_vista_reutilizable_solo_si_coinciden_criterios_y_filas(self):
        frame = MagicMock()
        criterio = {"razon": "", "nombre": "", "paterno": "", "materno": ""}
        fila = {"fme": "1", "razon": "EMPRESA", "oficina": "OFICINA", "pagina": 1}
        lista = {"total": 1, "empresas": [fila]}
        control = MagicMock()
        control.count.return_value = 1
        control.input_value.return_value = ""
        data = {"header": EMP_HEADER, "rows": [["", "1", "EMPRESA", "OFICINA"]]}
        with patch("rpc_detalles.validar_origen"), patch("rpc_detalles.por_id", return_value=control), \
             patch("rpc_detalles.visible", side_effect=lambda _, k: k == TABLA), \
             patch("rpc_detalles.leer_tabla", return_value=((1, 1, 1), data)):
            self.assertTrue(vista_coincide(frame, criterio, lista))
            lista["empresas"][0]["fme"] = "2"
            self.assertFalse(vista_coincide(frame, criterio, lista))
            control.input_value.return_value = "OTRO CRITERIO"
            self.assertFalse(vista_coincide(frame, criterio, lista))


    def test_umbral_inclusivo_y_modos(self):
        for total, limite, esperado in ((0, 10, False), (1, 10, True),
                (9, 9, True), (10, 10, False), (11, 10, False), (57, 0, False), (57, None, False)):
            self.assertEqual(extraccion_automatica(total, limite), esperado)
        with self.assertRaises(ValueError):
            extraccion_automatica(1, 31)
        self.assertTrue(listado_automatico(9))
        self.assertFalse(listado_automatico(10))
        self.assertFalse(listado_automatico(57))

    def test_listado_grande_no_descarga_paginas(self):
        with patch("rpc_detalles.listar") as listar:
            for cantidad in (10, 57):
                self.assertIsNone(listar_si_permitido(None, {}, None, None, cantidad))
            listar.assert_not_called()
            self.assertIs(listar_si_permitido(None, {}, None, None, 9), listar.return_value)
            listar.assert_called_once_with(None, {}, None, None, cantidad=9)

    def test_precarga_reutiliza_y_publica_cada_ficha(self):
        empresas = [{"fme": str(i), "razon": "EMPRESA", "oficina": "OFICINA", "pagina": 1}
                    for i in (1, 2, 3)]
        lista = {"empresas": empresas, "total": 3}
        frame = MagicMock()
        publicados = []
        restringida = {"estado": "RESTRINGIDA", "datos": {}, "socios": []}
        publica = {"estado": "PUBLICA", "datos": {}, "socios": [], "socios_estado": "COMPLETA"}
        with patch("rpc_detalles.vista_coincide", return_value=True), \
             patch("rpc_detalles.revisar", side_effect=[restringida, RpcError("Error ficticio"), publica]) as revisar:
            precargar_fichas(lambda: frame, {}, lista, threading.Event(), lambda _: None,
                             lambda empresa, ficha: publicados.append((empresa["fme"], ficha)))
        self.assertEqual([f for f, _ in publicados], ["1", "2", "3"])
        self.assertEqual([d["estado"] for _, d in publicados], ["RESTRINGIDA", "ERROR", "PUBLICA"])
        self.assertTrue(all(c.kwargs["reutilizar"] for c in revisar.call_args_list))

    def test_precarga_conserva_parcial_y_respeta_cancelacion(self):
        empresa = {"fme": "1", "razon": "EMPRESA", "oficina": "OFICINA", "pagina": 1}
        lista = {"empresas": [empresa, dict(empresa, fme="2")], "total": 2}
        cancelar = threading.Event()
        publicados = []
        def interrumpir(*args, **kwargs):
            kwargs["avance"]({"estado": "PUBLICA", "datos": {"FME": "1"},
                              "socios": [{"nombre": "SOCIO FICTICIO"}], "socios_estado": "CARGANDO"})
            cancelar.set()
            raise RpcError("Cancelado")
        with patch("rpc_detalles.vista_coincide", return_value=True), \
             patch("rpc_detalles.revisar", side_effect=interrumpir) as revisar:
            precargar_fichas(lambda: MagicMock(), {}, lista, cancelar, lambda _: None,
                             lambda e, f: publicados.append((e["fme"], f)))
        self.assertEqual(revisar.call_count, 1)
        self.assertEqual(publicados[-1][1]["socios_estado"], "INCOMPLETA")
        self.assertEqual(len(publicados[-1][1]["socios"]), 1)

    def test_evidencia_de_pagina_completa_sin_recortar_elemento(self):
        frame = MagicMock()
        with patch("rpc_detalles.validar_origen"):
            capturar_evidencia(frame, TABLA, Path("prueba.png"))
        elemento = frame.locator.return_value
        elemento.scroll_into_view_if_needed.assert_called_once()
        elemento.screenshot.assert_not_called()
        frame.page.screenshot.assert_called_once_with(path="prueba.png", full_page=True,
            timeout=15000, animations="disabled", scale="device")

    def test_evidencia_no_captura_pagina_principal_ajena(self):
        frame = MagicMock()
        frame.url = "https://rpc.economia.gob.mx/siger2/xhtml/index.xhtml"
        frame.page.url = "https://example.org/"
        with self.assertRaises(RpcError):
            capturar_evidencia(frame, TABLA, Path("prueba.png"))
        frame.page.screenshot.assert_not_called()


@unittest.skipUnless(os.getenv("RPC_BROWSER_TEST") == "1", "Integración Chromium opcional")
class RpcBrowserTests(unittest.TestCase):
    def test_tabla_visible_dos_paginas_y_capturas_originales(self):
        from playwright.sync_api import sync_playwright
        html = """<!doctype html><html><body style="min-height: 1200px">
        <h1>Encabezado de prueba</h1>
        <div class="ui-datatable" id="formValores:dataTableCaratula">
          <table><thead><tr><th></th><th>FME</th><th>Nombre/Razón Social</th><th>Oficina Registral</th></tr></thead>
            <tbody class="ui-datatable-data"><tr><td><input type="radio"></td><td>1</td><td>EMPRESA A</td><td>OFICINA</td></tr></tbody>
          </table>
          <div id="formValores:dataTableCaratula_paginator_bottom">
            <span id="estado">Página 1 de 2 (2 registros)</span>
            <span class="ui-paginator-next" onclick="avanzar()">Siguiente</span>
          </div>
        </div>
        <script>
          function avanzar() {
            document.querySelector('tbody').innerHTML =
              '<tr><td><input type="radio"></td><td>2</td><td>EMPRESA B</td><td>OFICINA</td></tr>';
            document.getElementById('estado').textContent = 'Página 2 de 2 (2 registros)';
          }
        </script></body></html>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 640, "height": 480})
                page.set_content(html)
                with tempfile.TemporaryDirectory() as tmp, patch("rpc_detalles.validar_origen"):
                    filas, evidencias = recorrer(page.main_frame, TABLA, threading.Event(),
                                                  lambda _: None, Path(tmp))
                    self.assertEqual([r["fme"] for r in filas], ["1", "2"])
                    for path in evidencias:
                        self.assertTrue(Path(path).read_bytes().startswith(b"\x89PNG"))
                        from PIL import Image
                        with Image.open(path) as img:
                            self.assertGreaterEqual(img.width, 640)
                            self.assertGreaterEqual(img.height, 1200)
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()


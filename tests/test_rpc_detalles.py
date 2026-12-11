"""Regresión RPC con registros sintéticos, sin sesión real ni tráfico de red."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from rpc_detalles import (TABLA, SOCIOS, RpcError, leer_paginador, convertir_filas,
                          recorrer, revisar, PAGO, REVISAR)

EMP_HEADER = ["", "FME", "Nombre/Razón Social", "Oficina Registral"]
SOC_HEADER = ["Estatus", "Nacionalidad", "Nombre", "Apellido paterno", "Apellido materno",
              "RFC", "CURP", "Serie", "Fecha de constitución", "Fecha de nacimiento",
              "Acciones", "Total", "Valor"]


class RpcTests(unittest.TestCase):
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
             patch("rpc_detalles.siguiente", return_value=((2, 2, 2), d2)):
            filas, evidencias = recorrer(frame, TABLA, threading.Event(), lambda _: None, Path(tmp))
        self.assertEqual([r["pagina"] for r in filas], [1, 2])
        self.assertEqual(len(evidencias), 2)
        self.assertEqual(frame.locator.return_value.screenshot.call_count, 2)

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


@unittest.skipUnless(os.getenv("RPC_BROWSER_TEST") == "1", "Integración Chromium opcional")
class RpcBrowserTests(unittest.TestCase):
    def test_tabla_visible_dos_paginas_y_capturas_originales(self):
        from playwright.sync_api import sync_playwright
        html = """<!doctype html><html><body>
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
                page = browser.new_page()
                page.set_content(html)
                with tempfile.TemporaryDirectory() as tmp, patch("rpc_detalles.validar_origen"):
                    filas, evidencias = recorrer(page.main_frame, TABLA, threading.Event(),
                                                  lambda _: None, Path(tmp))
                    self.assertEqual([r["fme"] for r in filas], ["1", "2"])
                    for path in evidencias:
                        self.assertTrue(Path(path).read_bytes().startswith(b"\x89PNG"))
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()

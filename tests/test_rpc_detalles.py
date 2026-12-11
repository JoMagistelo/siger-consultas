"""Regresión RPC con registros sintéticos, sin sesión real ni tráfico de red."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from rpc_detalles import (TABLA, SOCIOS, RpcError, leer_paginador, convertir_filas,
                          recorrer, revisar, listar, vista_coincide, PAGO, REVISAR,
                          extraccion_automatica, precargar_fichas, capturar_evidencia,
                          ampliar_pagina_socios, recorrer_socios)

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
             patch("rpc_detalles.siguiente", return_value=((2, 2, 2), d2)), \
             patch("rpc_detalles.validar_origen"):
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
                (10, 10, True), (11, 10, False), (57, 0, False), (57, None, True)):
            self.assertEqual(extraccion_automatica(total, limite), esperado)
        with self.assertRaises(ValueError):
            extraccion_automatica(1, 31)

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

    def test_evidencia_del_elemento_sin_redimensionar_archivo(self):
        frame = MagicMock()
        with patch("rpc_detalles.validar_origen"):
            capturar_evidencia(frame, TABLA, Path("prueba.png"))
        elemento = frame.locator.return_value
        elemento.scroll_into_view_if_needed.assert_called_once()
        elemento.screenshot.assert_called_once_with(path="prueba.png", timeout=15000,
                                                    animations="disabled", scale="css")


    def test_socios_sin_selector_publico_no_modifica_paginacion(self):
        frame = MagicMock()
        selector = frame.locator.return_value.locator.return_value
        selector.count.return_value = 0
        estado = (1, 27, 262)
        data = {"rows": [None] * 10}
        with patch("rpc_detalles.validar_origen"):
            self.assertEqual(ampliar_pagina_socios(frame, estado, data, threading.Event(), lambda _: None),
                             (estado, data))
        selector.select_option.assert_not_called()

    def test_socios_elige_opcion_publica_suficiente(self):
        frame = MagicMock()
        selector = frame.locator.return_value.locator.return_value
        selector.count.return_value = 1
        selector.is_enabled.return_value = True
        selector.evaluate.return_value = [{"value": str(n), "size": n} for n in (10, 50, 300, 500)]
        estado, data = (1, 27, 262), {"rows": [None] * 10}
        nuevo, contenido = (1, 1, 262), {"rows": [None] * 262}
        with patch("rpc_detalles.validar_origen"), \
             patch("rpc_detalles.leer_tabla", return_value=(nuevo, contenido)):
            self.assertEqual(ampliar_pagina_socios(frame, estado, data, threading.Event(), lambda _: None),
                             (nuevo, contenido))
        selector.select_option.assert_called_once_with(value="300", timeout=10000)

    def test_socios_mide_ajax_sin_guardar_datos_de_red(self):
        frame = MagicMock()
        estado, data = (1, 2, 20), {"rows": [None] * 10}
        def recorrido(*args, **kwargs):
            listener = frame.page.on.call_args.args[1]
            for method, url, tipo in (
                    ("POST", "https://rpc.economia.gob.mx/siger2/ficticio", "xhr"),
                    ("GET", "https://rpc.economia.gob.mx/siger2/ficticio", "xhr"),
                    ("POST", "https://otro.example/", "xhr")):
                req = MagicMock()
                req.method, req.url, req.resource_type = method, url, tipo
                listener(req)
            return [{"nombre": "FICTICIO"}] * 20, []
        with patch("rpc_detalles.leer_tabla", return_value=(estado, data)), \
             patch("rpc_detalles.ampliar_pagina_socios", return_value=(estado, data)), \
             patch("rpc_detalles.recorrer", side_effect=recorrido):
            socios, metricas = recorrer_socios(frame, threading.Event(), lambda _: None)
        self.assertEqual(len(socios), 20)
        self.assertEqual(metricas["paginas"], 2)
        self.assertEqual(metricas["post_ajax"], 1)
        self.assertEqual(set(metricas), {"paginas", "post_ajax", "segundos"})
        frame.page.remove_listener.assert_called_once_with("request", frame.page.on.call_args.args[1])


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

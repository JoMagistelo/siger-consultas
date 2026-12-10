import queue
import threading
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from openpyxl import load_workbook
from core import preparar
from nomina import (Resultado, analizar_respuesta, preparar_nombres, es_respuesta,
                    exportar_nomina, normalizar, consultar, API, abrir_pagina, ejecutar_lote,
                    ACCION_TIMEOUT_MS, RESPUESTA_TIMEOUT_MS, NAVEGACION_TIMEOUT_MS, URL, PORTAL_HOME, campo_busqueda)


def respuesta(filas, total=None):
    return {"data": {"consultaNominaPorNombre": {
        "servPubTotalSector": len(filas) if total is None else total,
        "listDtoServidorPublicoDto": filas}}}


def fila(puesto="PUESTO A"):
    return dict(nombre="PERSONA DE PRUEBA", institution="INSTITUCION FICTICIA",
                puesto=puesto, sueldoBruto=1000.0, sueldoNeto=800.0)


class NominaTests(unittest.TestCase):
    def test_varias_coincidencias(self):
        total, filas = analizar_respuesta(respuesta([fila(), fila("PUESTO B")]))
        self.assertEqual(total, 2)
        self.assertEqual(filas[1]["puesto"], "PUESTO B")

    def test_cero_y_error_no_se_confunden(self):
        self.assertEqual(analizar_respuesta(respuesta([])), (0, []))
        for datos in ({"errors": [{"message": "error"}]}, {}, respuesta([], 2)):
            with self.assertRaises(ValueError):
                analizar_respuesta(datos)

    def test_nombres(self):
        self.assertEqual(preparar_nombres(" persona  prueba\nPERSONA PRUEBA\notra persona"),
                         ["PERSONA PRUEBA", "OTRA PERSONA"])

    def test_normalizar_acentos_y_espacios(self):
        self.assertEqual(normalizar("  José   Álvarez  Muñoz "), "JOSE ALVAREZ MUNOZ")
        self.assertEqual(normalizar("María Güemes"), "MARIA GUEMES")
        self.assertEqual(normalizar("Jose\u0301 Pe\u0301rez"), "JOSE PEREZ")
        self.assertEqual(normalizar("JOSE PEREZ"), "JOSE PEREZ")

    def test_deduplicar_nombres_normalizados(self):
        self.assertEqual(preparar_nombres("José Pérez\nJOSE PEREZ\nMaría López"),
                         ["JOSE PEREZ", "MARIA LOPEZ"])

    def test_consultar_envia_sin_acentos_y_conserva_respuesta(self):
        pagina = MagicMock()
        pagina.url = URL
        pagina.locator.return_value.filter.return_value.count.return_value = 1
        pagina.locator.return_value.count.return_value = 1
        evento = pagina.expect_event.return_value.__enter__.return_value
        req = evento.value
        req.url = API
        req.method = "POST"
        req.post_data_json = {"operationName": "consultaNombre", "variables": {"nombre": "JOSE PEREZ"}}
        res = req.response.return_value
        res.url, res.request, res.status = API, req, 200
        dato = fila()
        dato["nombre"] = "JOSÉ PÉREZ"
        dato["institution"] = "INSTITUCIÓN FICTICIA"
        res.json.return_value = respuesta([dato])
        with patch("nomina.clic_opcional"):
            total, detalles = consultar(pagina, " José  Pérez ")
        pagina.locator.assert_any_call("#apfName")
        pagina.locator.return_value.fill.assert_called_once_with("JOSE PEREZ", timeout=ACCION_TIMEOUT_MS)
        self.assertEqual(pagina.expect_event.call_args.args[0], "requestfinished")
        self.assertEqual(pagina.expect_event.call_args.kwargs["timeout"], RESPUESTA_TIMEOUT_MS)
        filtro = pagina.expect_event.call_args.kwargs["predicate"]
        r = SimpleNamespace(url=API, request=SimpleNamespace(method="POST",
            post_data_json={"operationName": "consultaNombre", "variables": {"nombre": "JOSE PEREZ"}}))
        self.assertTrue(filtro(req))
        self.assertFalse(filtro(r.request))
        pagina.wait_for_timeout.assert_not_called()
        self.assertEqual(total, 1)
        self.assertEqual(detalles[0]["nombre"], "JOSÉ PÉREZ")
        self.assertEqual(detalles[0]["institution"], "INSTITUCIÓN FICTICIA")

    def test_correlacion(self):
        r = SimpleNamespace(url=API, request=SimpleNamespace(method="POST",
            post_data_json={"operationName": "consultaNombre", "variables": {"nombre": "PERSONA PRUEBA"}}))
        self.assertTrue(es_respuesta(r, "PERSONA PRUEBA"))
        self.assertFalse(es_respuesta(r, "OTRA PERSONA"))

    def test_excel(self):
        encontrados = Resultado("PERSONA DE PRUEBA", "ENCONTRADO", 2, [fila(), fila("=1+1")])
        sin = Resultado("OTRA PERSONA", "SIN RESULTADOS", 0)
        error = Resultado("ERROR PRUEBA", "ERROR", observacion="HTTP 503")
        with tempfile.TemporaryDirectory() as tmp:
            ruta = str(Path(tmp) / "salida.xlsx")
            exportar_nomina([encontrados, sin, error], ruta,
                            [preparar("PERSONA DE PRUEBA", "PERSONA")])
            wb = load_workbook(ruta)
            try:
                self.assertEqual(wb.sheetnames, ["SIGER", "Nómina APF"])
                ws = wb["Nómina APF"]
                self.assertEqual(ws.max_row, 5)
                self.assertEqual(ws["G2"].value, 1000)
                self.assertEqual(ws["F3"].data_type, "s")
                self.assertEqual(ws["C4"].value, 0)
                self.assertIsNone(ws["C5"].value)
            finally:
                wb.close()


    def test_formulario_directo_no_espera_avisos_ausentes(self):
        contexto = MagicMock()
        pagina = contexto.new_page.return_value
        pagina.url = URL
        pagina.goto.return_value.status = 200
        continuar, aceptar, campo = MagicMock(), MagicMock(), MagicMock()
        continuar.is_visible.return_value = aceptar.is_visible.return_value = False
        campo.count.return_value = 1
        campo.is_visible.return_value = campo.is_editable.return_value = True
        pagina.locator.side_effect = lambda selector: {
            "a.fadeIn2": continuar, "#modal-apf a.modal-close": aceptar, "#apfName": campo
        }[selector]
        continuar.filter.return_value = continuar
        aceptar.filter.return_value = aceptar
        fases = []
        with patch("nomina.clic_opcional") as clic:
            self.assertIs(abrir_pagina(contexto, fases.append), pagina)
            clic.assert_not_called()
        pagina.wait_for_timeout.assert_not_called()
        self.assertLessEqual(pagina.goto.call_args.kwargs["timeout"], NAVEGACION_TIMEOUT_MS)
        self.assertEqual(fases[-1], "Formulario de Nómina listo.")

    def test_avisos_visibles_se_cierran_antes_del_formulario(self):
        contexto = MagicMock()
        pagina = contexto.new_page.return_value
        pagina.url = URL
        pagina.goto.return_value.status = 200
        continuar, aceptar, campo = MagicMock(), MagicMock(), MagicMock()
        continuar.filter.return_value = continuar
        aceptar.filter.return_value = aceptar
        continuar.is_visible.side_effect = [True, False, False]
        aceptar.is_visible.side_effect = [True, False]
        campo.count.return_value = 1
        campo.is_visible.return_value = campo.is_editable.return_value = True
        pagina.locator.side_effect = lambda selector: {
            "a.fadeIn2": continuar, "#modal-apf a.modal-close": aceptar, "#apfName": campo
        }[selector]
        with patch("nomina.clic_opcional", return_value=True) as clic:
            self.assertIs(abrir_pagina(contexto), pagina)
            self.assertEqual([c.args[0] for c in clic.call_args_list], [continuar, aceptar])
            self.assertTrue(all(0 < c.args[1] <= 1000 for c in clic.call_args_list))

    def test_fallo_de_carga_no_repite_arranque_por_cada_nombre(self):
        from playwright.sync_api import TimeoutError
        avisos = queue.Queue()
        with patch("playwright.sync_api.sync_playwright") as pw, \
             patch("nomina.abrir_pagina", side_effect=TimeoutError("Portal no disponible")) as abrir:
            ejecutar_lote([(0, "PERSONA UNO"), (1, "PERSONA DOS")], threading.Event(), avisos)
        mensajes = list(avisos.queue)
        filas = [dato for clase, dato in mensajes if clase == "fila"]
        self.assertEqual(abrir.call_count, 1)
        self.assertEqual(len(filas), 1)
        self.assertEqual(filas[0][0], 0)
        self.assertEqual(filas[0][1].estado, "ERROR")
        self.assertIsNone(filas[0][1].total)
        self.assertIn(("fin", None), mensajes)
        self.assertTrue(any(clase == "fase" for clase, _ in mensajes))

    def test_respuesta_incompleta_o_timeout_no_es_cero(self):
        from playwright.sync_api import TimeoutError
        pagina = MagicMock()
        pagina.url = URL
        pagina.locator.return_value.filter.return_value.count.return_value = 1
        pagina.locator.return_value.count.return_value = 1
        pagina.expect_event.side_effect = TimeoutError("Sin cuerpo completo")
        with patch("nomina.clic_opcional"):
            with self.assertRaises(TimeoutError):
                consultar(pagina, "PERSONA UNO")


    def test_campo_alternativo_no_usa_inputs_genericos(self):
        pagina = MagicMock()
        pagina.locator.return_value.is_visible.return_value = False
        role = pagina.get_by_role.return_value
        role.count.return_value = 1
        role.is_visible.return_value = True
        self.assertIs(campo_busqueda(pagina), role)
        pagina.get_by_role.assert_called_once_with("textbox", name="Nombre del Servidor Público", exact=True)
        role.count.return_value = 2
        pagina.get_by_placeholder.return_value.count.return_value = 0
        self.assertIsNone(campo_busqueda(pagina))

    def test_fallback_a_portal_inicio_tras_http_error(self):
        contexto = MagicMock()
        pagina = contexto.new_page.return_value
        pagina.url = URL
        pagina.goto.side_effect = [SimpleNamespace(status=404), SimpleNamespace(status=200)]
        continuar, aceptar, campo = MagicMock(), MagicMock(), MagicMock()
        continuar.filter.return_value = continuar
        aceptar.filter.return_value = aceptar
        continuar.is_visible.return_value = aceptar.is_visible.return_value = False
        campo.count.return_value = 1
        campo.is_visible.return_value = campo.is_editable.return_value = True
        pagina.locator.side_effect = lambda selector: {
            "a.fadeIn2": continuar, "#modal-apf a.modal-close": aceptar, "#apfName": campo
        }[selector]
        self.assertIs(abrir_pagina(contexto), pagina)
        self.assertEqual([c.args[0] for c in pagina.goto.call_args_list], [URL, PORTAL_HOME])
        self.assertTrue(all(c.kwargs["wait_until"] == "commit" for c in pagina.goto.call_args_list))

    def test_cancelacion_no_envia_consulta(self):
        contexto = MagicMock()
        cancelar = threading.Event()
        cancelar.set()
        with self.assertRaises(InterruptedError):
            abrir_pagina(contexto, cancelar=cancelar)
        contexto.new_page.return_value.goto.assert_not_called()

    def test_no_envia_criterio_en_dominio_distinto(self):
        pagina = MagicMock()
        pagina.url = "https://otro.example/"
        with self.assertRaises(ValueError):
            consultar(pagina, "PERSONA UNO")
        pagina.locator.return_value.fill.assert_not_called()

    def test_bienvenida_reintenta_clic_que_no_produce_avance(self):
        contexto = MagicMock()
        pagina = contexto.new_page.return_value
        pagina.url = URL
        pagina.goto.return_value.status = 200
        continuar, aceptar, campo = MagicMock(), MagicMock(), MagicMock()
        continuar.filter.return_value = continuar
        aceptar.filter.return_value = aceptar
        aceptar.is_visible.return_value = False
        campo.count.return_value = 1
        campo.is_visible.return_value = campo.is_editable.return_value = True
        pagina.locator.side_effect = lambda selector: {
            "a.fadeIn2": continuar, "#modal-apf a.modal-close": aceptar, "#apfName": campo
        }[selector]
        reloj = [0.0]
        fases = []
        with patch("nomina.time.monotonic", side_effect=lambda: reloj[0]), \
             patch("nomina.clic_opcional", return_value=True) as clic:
            continuar.is_visible.side_effect = lambda: clic.call_count < 2
            pagina.wait_for_timeout.side_effect = lambda ms: reloj.__setitem__(0, reloj[0] + ms / 1000)
            self.assertIs(abrir_pagina(contexto, fases.append), pagina)
            self.assertEqual(clic.call_count, 2)
            self.assertTrue(all(c.args[0] is continuar for c in clic.call_args_list))
            self.assertGreaterEqual(reloj[0], 1.5)
            self.assertLess(reloj[0], 3)
            self.assertIn("Abriendo el sitio de Nómina (intento 2/4)…", fases)
            self.assertEqual(fases[-1], "Formulario de Nómina listo.")

    def test_bienvenida_persistente_limita_reintentos_y_no_envia(self):
        from playwright.sync_api import TimeoutError
        contexto = MagicMock()
        pagina = contexto.new_page.return_value
        pagina.url = URL
        pagina.goto.return_value.status = 200
        continuar, aceptar, campo = MagicMock(), MagicMock(), MagicMock()
        continuar.filter.return_value = continuar
        aceptar.filter.return_value = aceptar
        continuar.is_visible.return_value = True
        aceptar.is_visible.return_value = False
        pagina.locator.side_effect = lambda selector: {
            "a.fadeIn2": continuar, "#modal-apf a.modal-close": aceptar, "#apfName": campo
        }[selector]
        reloj = [0.0]
        pagina.wait_for_timeout.side_effect = lambda ms: reloj.__setitem__(0, reloj[0] + ms / 1000)
        with patch("nomina.time.monotonic", side_effect=lambda: reloj[0]), \
             patch("nomina.clic_opcional", return_value=True) as clic:
            with self.assertRaisesRegex(TimeoutError, "sigue visible tras 4 intentos"):
                abrir_pagina(contexto)
            self.assertEqual(clic.call_count, 8)
            self.assertLess(reloj[0], 20)
            campo.fill.assert_not_called()
            pagina.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

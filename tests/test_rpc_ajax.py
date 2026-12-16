"""Pruebas del transporte híbrido; datos ficticios, sin contactar SIGER."""
import threading
import unittest
from unittest.mock import MagicMock, patch

from rpc_ajax import coincide_respuesta, solicitar_pagina, busqueda_nativa
from rpc_detalles import SOCIOS, siguiente, vista_coincide
from test_rpc_transporte import HEADER, peticion, respuesta_socios
from rpc_transporte import filas_xml


class RpcAjaxTests(unittest.TestCase):
    def test_sin_widget_no_despacha(self):
        frame = MagicMock()
        with patch("rpc_ajax.parametros_pagina", return_value=None) as params:
            self.assertIsNone(solicitar_pagina(frame, SOCIOS, 1, 27, 262))
        self.assertEqual(params.call_count, 1)
        frame.page.expect_response.assert_not_called()

    def test_correlacion_exacta_pagina_y_frame(self):
        frame = MagicMock()
        req = peticion(respuesta_socios(10, 262), fuente=SOCIOS, frame=frame)
        response = req.response()
        response.request = req
        self.assertTrue(coincide_respuesta(response, frame, SOCIOS, {"first": 10, "rows": 10}))
        self.assertFalse(coincide_respuesta(response, frame, SOCIOS, {"first": 20, "rows": 10}))
        self.assertFalse(coincide_respuesta(response, frame, SOCIOS, {"first": 10, "rows": 20}))
        self.assertFalse(coincide_respuesta(response, MagicMock(), SOCIOS, {"first": 10, "rows": 10}))

    def test_despacho_unico_y_lectura_xml(self):
        frame = MagicMock()
        response = peticion(respuesta_socios(10, 262)).response()
        frame.page.expect_response.return_value.__enter__.return_value.value = response
        params = {"first": 10, "rows": 10}
        with patch("rpc_ajax.parametros_pagina", return_value=params) as p:
            datos = solicitar_pagina(frame, SOCIOS, 1, 27, 262)
        self.assertEqual(len(datos["filas"]), 10)
        self.assertEqual(datos["cantidad_esperada"], 10)
        self.assertEqual(p.call_count, 2)
        self.assertTrue(p.call_args.kwargs["ejecutar"])
        frame.page.expect_response.assert_called_once()

    def test_timeout_no_repite_peticion(self):
        frame = MagicMock()
        frame.page.expect_response.return_value.__exit__.side_effect = TimeoutError
        with patch("rpc_ajax.parametros_pagina", return_value={"first": 10, "rows": 10}) as p:
            with self.assertRaises(TimeoutError):
                solicitar_pagina(frame, SOCIOS, 1, 27, 262)
        self.assertEqual(p.call_count, 2)

    def test_redirect_no_se_interpreta_como_pagina(self):
        frame = MagicMock()
        response = peticion('<partial-response><redirect url="login"/></partial-response>').response()
        frame.page.expect_response.return_value.__enter__.return_value.value = response
        with patch("rpc_ajax.parametros_pagina", return_value={"first": 10, "rows": 10}):
            with self.assertRaises(ValueError):
                solicitar_pagina(frame, SOCIOS, 1, 27, 262)

    def test_pagina_xml_no_relee_dom_ni_pulsa(self):
        frame = MagicMock()
        filas = filas_xml(respuesta_socios(10, 262), SOCIOS)
        confirmada = {"paginador": "Página 2 de 27 (262 registros)", "filas": 10,
                      "primera": filas[0]}
        with patch("rpc_detalles.validar_origen"), \
             patch("rpc_detalles.solicitar_pagina", return_value={"filas": filas, "cantidad_esperada": 10}), \
             patch("rpc_detalles.estado_pagina", return_value=confirmada), \
             patch("rpc_detalles.leer_tabla") as leer:
            estado, datos = siguiente(frame, SOCIOS, 1, 27, 262, threading.Event(), header=HEADER)
        self.assertEqual(estado, (2, 27, 262))
        self.assertEqual(datos["transporte"], "AJAX_XML")
        leer.assert_not_called()
        frame.locator.assert_not_called()

    def test_xml_ambiguo_usa_dom_de_misma_peticion(self):
        frame = MagicMock()
        filas = filas_xml(respuesta_socios(10, 262), SOCIOS)
        confirmada = {"paginador": "Página 2 de 27 (262 registros)", "filas": 10, "primera": filas[0]}
        with patch("rpc_detalles.validar_origen"), \
             patch("rpc_detalles.solicitar_pagina", return_value={"filas": None, "cantidad_esperada": 10}) as solicitar, \
             patch("rpc_detalles.estado_pagina", return_value=confirmada), \
             patch("rpc_detalles.leer_tabla", return_value=((2, 27, 262), {"rows": filas, "header": HEADER})):
            _, datos = siguiente(frame, SOCIOS, 1, 27, 262, threading.Event(), header=HEADER)
        self.assertEqual(datos["transporte"], "AJAX_DOM")
        solicitar.assert_called_once()
        frame.locator.assert_not_called()

    def test_error_despacho_no_fallback_por_clic(self):
        frame = MagicMock()
        with patch("rpc_detalles.validar_origen"), \
             patch("rpc_detalles.solicitar_pagina", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                siguiente(frame, SOCIOS, 1, 27, 262, threading.Event(), header=HEADER)
        frame.locator.assert_not_called()

    def test_regreso_formulario_limpio_solo_con_filas_identicas(self):
        frame = MagicMock()
        criterio = {"razon": "", "nombre": "PERSONA FICTICIA", "paterno": "", "materno": ""}
        lista = {"total": 1, "empresas": [{"fme": "1", "razon": "EMPRESA", "oficina": "OFICINA", "pagina": 1}]}
        control = MagicMock()
        control.count.return_value = 1
        control.input_value.return_value = ""
        data = {"header": ["", "FME", "Nombre/Razón Social", "Oficina Registral"],
                "rows": [["", "1", "EMPRESA", "OFICINA"]]}
        with patch("rpc_detalles.validar_origen"), patch("rpc_detalles.por_id", return_value=control), \
             patch("rpc_detalles.visible", side_effect=lambda _, k: k == "formValores:dataTableCaratula"), \
             patch("rpc_detalles.leer_tabla", return_value=((1, 1, 1), data)):
            self.assertFalse(vista_coincide(frame, criterio, lista))
            self.assertTrue(vista_coincide(frame, criterio, lista, permitir_formulario_limpio=True))
            lista["empresas"][0]["fme"] = "2"
            self.assertFalse(vista_coincide(frame, criterio, lista, permitir_formulario_limpio=True))

    def test_fragmento_tr_con_id_de_tabla(self):
        xml = respuesta_socios(10, 262, fragmento=True).replace(SOCIOS + "_data", SOCIOS)
        self.assertEqual(len(filas_xml(xml, SOCIOS)), 10)


if __name__ == "__main__":
    unittest.main()

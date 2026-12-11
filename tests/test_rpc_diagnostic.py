"""Pruebas locales del alcance del diagnóstico, sin acceso a SIGER."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from diagnosticar_rpc import permitido, capturar, guardar, JS_ESTRUCTURA


class RpcDiagnosticTests(unittest.TestCase):
    def test_restringe_origen(self):
        self.assertTrue(permitido("https://rpc.economia.gob.mx/siger2/index.xhtml"))
        for url in ("https://rpc.economia.gob.mx.ejemplo.test/siger2/",
                    "http://rpc.economia.gob.mx/siger2/",
                    "https://rpc.economia.gob.mx:444/siger2/",
                    "https://rpc.economia.gob.mx/otro/"):
            self.assertFalse(permitido(url))

    def test_omite_login_y_dominios_ajenos(self):
        contexto = MagicMock()
        pagina = MagicMock()
        pagina.is_closed.return_value = False
        contexto.pages = [pagina]
        externo, login, consulta = MagicMock(), MagicMock(), MagicMock()
        externo.url = "https://ejemplo.test/"
        login.url = consulta.url = "https://rpc.economia.gob.mx/siger2/index.xhtml"
        login.locator.return_value.count.return_value = 1
        consulta.locator.return_value.count.return_value = 0
        consulta.evaluate.return_value = {"tables": [{"visible_rows": 10}]}
        pagina.frames = [externo, login, consulta]
        self.assertEqual(capturar(contexto), [{"tables": [{"visible_rows": 10}]}])
        externo.evaluate.assert_not_called()
        login.evaluate.assert_not_called()

    def test_guarda_json_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "diagnostico" / "estructura.json"
            muestras = [{"paso": "01_formulario", "frames": []}]
            guardar(path, muestras)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                             {"version": 1, "muestras": muestras})


@unittest.skipUnless(os.getenv("RPC_BROWSER_TEST") == "1", "Integración Chromium opcional")
class RpcDiagnosticBrowserTests(unittest.TestCase):
    def test_estructura_sin_valores_privados(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_content("""
                <form id="formValores">
                  <input type="hidden" name="javax.faces.ViewState" value="TOKEN_FICTICIO_SECRETO">
                  <label for="nombre">Nombre</label><input id="nombre" value="PERSONA FICTICIA SECRETA">
                  <div id="formValores:dataTableCaratula" class="ui-datatable">
                    <table><thead><tr><th>FME</th><th>Nombre/Razón Social</th><th>RFC</th></tr></thead>
                      <tbody><tr><td>7654321</td><td>EMPRESA FICTICIA SECRETA</td><td>AAAA010101AAA</td></tr></tbody>
                    </table>
                    <div class="ui-paginator">Página 1 de 6 (57 registros)
                      <a class="ui-paginator-next" href="#">Siguiente</a>
                    </div>
                  </div>
                  <button id="formValores:revisar" onclick="PrimeFaces.ab({s:'formValores:revisar',u:'formValores:panel'})">Revisar</button>
                </form>""")
                data = page.evaluate(JS_ESTRUCTURA)
                raw = json.dumps(data, ensure_ascii=False)
                for secreto in ("TOKEN_FICTICIO_SECRETO", "PERSONA FICTICIA SECRETA",
                                "EMPRESA FICTICIA SECRETA", "AAAA010101AAA", "7654321", "PrimeFaces.ab"):
                    self.assertNotIn(secreto, raw)
                self.assertEqual(data["tables"][0]["visible_rows"], 1)
                self.assertEqual(data["tables"][0]["paginators"][0]["page"], [1, 6, 57])
                self.assertIn("formValores:panel", raw)
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()

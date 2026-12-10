"""Integración Playwright sin red real; opt-in después de instalar Chromium."""
import os
import unittest
from unittest.mock import patch

from nomina import abrir_pagina, consultar


@unittest.skipUnless(os.getenv("NOMINA_BROWSER_TEST") == "1", "Requiere Chromium instalado")
class NominaBrowserIntegration(unittest.TestCase):
    def test_formulario_y_graphql_completo_sin_portal_real(self):
        from playwright.sync_api import sync_playwright
        url = "https://nomina-fixture.test/nomina"
        api = "https://nomina-fixture.test/consultas/"
        html = """
        <!doctype html><html><body>
        <input id="apfName">
        <a class="btn btn-custom" href="#" id="buscar">Buscar</a>
        <script>
        document.getElementById('buscar').addEventListener('click', async e => {
          e.preventDefault();
          await fetch('/consultas/', {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({operationName: 'consultaNombre',
              variables: {nombre: document.getElementById('apfName').value}})
          }).then(r => r.json());
        });
        </script></body></html>
        """
        data = {"data": {"consultaNominaPorNombre": {
            "servPubTotalSector": 1,
            "listDtoServidorPublicoDto": [{
                "nombre": "PERSONA FICTICIA", "institution": "INSTITUCION FICTICIA",
                "puesto": "PUESTO DE PRUEBA", "sueldoBruto": 1000, "sueldoNeto": 800
            }]
        }}}
        requests = []

        def route_handler(route):
            if route.request.url == url:
                route.fulfill(status=200, content_type="text/html", body=html)
            elif route.request.url == api:
                requests.append(route.request.post_data_json)
                route.fulfill(status=200, json=data)
            else:
                route.abort()

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                context = browser.new_context()
                context.route("**/*", route_handler)
                with patch("nomina.URL", url), patch("nomina.API", api):
                    phases = []
                    page = abrir_pagina(context, phases.append)
                    total, rows = consultar(page, "Pérsona Ficticia", phases.append)
                    self.assertEqual(total, 1)
                    self.assertEqual(rows[0]["sueldoNeto"], 800)
                    self.assertEqual(requests[0]["variables"]["nombre"], "PERSONA FICTICIA")
                    self.assertIn("Formulario de Nómina listo.", phases)
            finally:
                browser.close()

    def test_bienvenida_ignora_primer_clic_y_avanza_en_segundo(self):
        from playwright.sync_api import sync_playwright
        url = "https://nomina-fixture.test/nomina"
        html = """<!doctype html><html><body>
        <a class="fadeIn2" id="continuar" href="#">Continuar al sitio</a>
        <input id="apfName" hidden>
        <script>
        let clicks = 0;
        const enlace = document.getElementById('continuar');
        enlace.addEventListener('click', e => {
          e.preventDefault();
          if (++clicks === 2) {
            enlace.hidden = true;
            document.getElementById('apfName').hidden = false;
          }
        });
        </script></body></html>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                context = browser.new_context()
                context.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html", body=html)
                              if route.request.url == url else route.abort())
                with patch("nomina.URL", url):
                    fases = []
                    page = abrir_pagina(context, fases.append)
                    self.assertTrue(page.locator("#apfName").is_visible())
                    self.assertFalse(page.locator("#continuar").is_visible())
                    self.assertIn("Abriendo el sitio de Nómina (intento 2/4)…", fases)
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()

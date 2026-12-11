"""Diagnóstico manual de dos acciones de SIGER; solo métricas, nunca registros."""
import json
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from core import SIGER_URL
from diagnosticar_rpc import permitido

TABLA = "formAltaSocio:tablaSocios"


class Contador(HTMLParser):
    def __init__(self, directo=False):
        super().__init__(convert_charrefs=True)
        self.directo = directo
        self.en_cuerpo = False
        self.filas = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tbody":
            self.en_cuerpo = attrs.get("id") == TABLA + "_data"
        if tag == "tr" and (self.directo or self.en_cuerpo):
            if "data-ri" in attrs and "ui-datatable-empty-message" not in attrs.get("class", ""):
                self.filas += 1

    def handle_endtag(self, tag):
        if tag == "tbody":
            self.en_cuerpo = False


def medir_xml(xml):
    """Cuenta solo filas de socios de una actualización JSF identificable."""
    try:
        raiz = ET.fromstring(xml)
    except ET.ParseError:
        return None
    if raiz.tag != "partial-response" or raiz.find("error") is not None:
        return None
    cantidades = []
    for update in raiz.findall(".//update"):
        identificador = update.get("id", "")
        html = update.text or ""
        if identificador == TABLA + "_data":
            contador = Contador(directo=True)
        elif identificador == TABLA or TABLA + "_data" in html:
            contador = Contador()
        else:
            continue
        contador.feed(html)
        cantidades.append(contador.filas)
    return max(cantidades) if cantidades else None


def main():
    from playwright.sync_api import sync_playwright
    print("Prueba manual de red RPC: no automatiza consultas ni guarda respuestas.")
    with sync_playwright() as pw:
        browser = None
        for canal in ("chrome", "msedge", None):
            try:
                browser = pw.chromium.launch(channel=canal, headless=False)
                break
            except Exception:
                continue
        if browser is None:
            print("No se pudo abrir el navegador.")
            return 1
        try:
            contexto = browser.new_context(locale="es-MX")
            page = contexto.new_page()
            page.goto(SIGER_URL, wait_until="domcontentloaded", timeout=45000)
            input("Inicia sesión manualmente y abre una ficha pública con muchos socios, SIN abrir el modal. Enter cuando esté lista.")
            for nombre, instruccion in (
                ("abrir_socios", "Abre el modal de socios y espera a que aparezca la tabla."),
                ("pagina_2", "Pulsa página 2 y espera a que aparezcan las filas."),
            ):
                muestras = []
                inicios = {}

                def iniciar(req):
                    try:
                        if permitido(req.url) and req.method == "POST" and req.resource_type in ("xhr", "fetch"):
                            inicios[req] = True
                    except Exception:
                        pass

                def terminar(req):
                    inicio = inicios.pop(req, None)
                    if inicio is None:
                        return
                    muestra = {}
                    # Usar la duración del navegador: input() puede diferir la entrega de eventos.
                    try:
                        duracion = req.timing.get("responseEnd", -1)
                        muestra["ms"] = round(duracion) if duracion >= 0 else None
                    except Exception:
                        muestra["ms"] = None
                    try:
                        resp = req.response()
                        muestra["http"] = resp.status
                        muestra["filas_socios_en_xml"] = medir_xml(resp.text())
                    except Exception:
                        muestra["filas_socios_en_xml"] = None
                    muestras.append(muestra)

                contexto.on("request", iniciar)
                contexto.on("requestfinished", terminar)
                try:
                    input(instruccion + " Regresa aquí y pulsa Enter. ")
                    # Procesar eventos acumulados durante el input de la terminal.
                    page.wait_for_timeout(800)
                finally:
                    contexto.remove_listener("request", iniciar)
                    contexto.remove_listener("requestfinished", terminar)
                print(json.dumps({"fase": nombre, "post_completados": len(muestras),
                                  "post_pendientes": len(inicios), "respuestas": muestras},
                                 ensure_ascii=False))
            print("Comparte solamente las dos líneas JSON anteriores. null significa formato no reconocido, no cero socios.")
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

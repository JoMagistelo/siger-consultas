"""Pruebas sintéticas de transporte RPC; sin portal, credenciales ni datos reales."""
import json
import unittest
from html import escape
from unittest.mock import Mock
from urllib.parse import urlencode

from rpc_detalles import convertir_filas
from rpc_transporte import (
    ABRIR_SOCIOS, EMPRESAS, SOCIOS, filas_xml, resumen_xml,
    resumen_peticion, socios_completos_respuesta, solicitud,
)

HEADER = ["Estatus", "Nacionalidad", "Nombre", "Apellido paterno", "Apellido materno",
          "RFC", "CURP", "Serie", "Fecha de constitución", "Fecha de nacimiento",
          "Acciones", "Total", "Valor"]
URL = "https://rpc.economia.gob.mx/siger2/xhtml/consulta/prueba.xhtml"


def respuesta_socios(n, total, fragmento=False):
    filas = []
    for i in range(n):
        celdas = ["Activo", "Mexicana", f"SOCIO FICTICIO {i}", "PRUEBA", "DOS", "",
                  "NO_GUARDAR_CURP", "A", "", "NO_GUARDAR_NACIMIENTO", "1", "100", "100"]
        filas.append("<tr>" + "".join(f"<td>{escape(c)}</td>" for c in celdas) + "</tr>")
    html = "".join(filas)
    if not fragmento:
        html = f'<table><tbody id="{SOCIOS}_data">{html}</tbody></table><script>rowCount:{total}</script>'
    update = SOCIOS + "_data" if fragmento else SOCIOS
    return f'<partial-response><changes><update id="{update}"><![CDATA[{html}]]></update><update id="javax.faces.ViewState"><![CDATA[TOKEN_PRIVADO]]></update></changes></partial-response>'


def peticion(cuerpo, *, fuente=ABRIR_SOCIOS, url=URL, frame=None):
    req = Mock()
    req.method, req.resource_type, req.url = "POST", "xhr", url
    req.frame = frame
    req.post_data = urlencode({"javax.faces.source": fuente,
                               "javax.faces.ViewState": "TOKEN_PRIVADO",
                               "formValores:nombre": "PERSONA_PRIVADA",
                               SOCIOS + "_first": "10", SOCIOS + "_rows": "10"})
    req.timing = {"responseEnd": 123.4}
    req.response.return_value.status = 200
    req.response.return_value.url = url
    req.response.return_value.text.return_value = cuerpo
    return req


class RpcTransportTests(unittest.TestCase):
    def test_respuesta_paginada_no_equivale_a_total(self):
        xml = respuesta_socios(10, 262)
        info = resumen_xml(xml)
        self.assertEqual(info["socios_filas_respuesta"], 10)
        self.assertEqual(info["socios_total_anunciado"], 262)
        primeras = convertir_filas({"header": HEADER, "rows": filas_xml(xml, SOCIOS)}, SOCIOS, 262)
        frame = object()
        self.assertIsNone(socios_completos_respuesta([peticion(xml, frame=frame)], frame, 262,
                                                        primeras, convertir_filas, HEADER))

    def test_respuesta_completa_verificada(self):
        xml = respuesta_socios(262, 262)
        filas = filas_xml(xml, SOCIOS)
        primeras = convertir_filas({"header": HEADER, "rows": filas[:10]}, SOCIOS, 262)
        frame = object()
        completos = socios_completos_respuesta([peticion(xml, frame=frame)], frame, 262,
                                                  primeras, convertir_filas, HEADER)
        self.assertEqual(len(completos), 262)
        self.assertEqual(completos[:10], primeras)
        self.assertNotIn("NO_GUARDAR_CURP", str(completos))
        self.assertNotIn("NO_GUARDAR_NACIMIENTO", str(completos))

    def test_rechaza_otra_vista_y_otras_filas(self):
        xml = respuesta_socios(12, 12)
        primeras = convertir_filas({"header": HEADER, "rows": filas_xml(xml, SOCIOS)[:10]},
                                    SOCIOS, 12)
        frame = object()
        self.assertIsNone(socios_completos_respuesta([peticion(xml, frame=object())], frame,
                                                        12, primeras, convertir_filas, HEADER))
        primeras[0]["nombre"] = "OTRA EMPRESA"
        self.assertIsNone(socios_completos_respuesta([peticion(xml, frame=frame)], frame,
                                                        12, primeras, convertir_filas, HEADER))

    def test_diagnostico_sin_valores_privados(self):
        info = resumen_peticion(peticion(respuesta_socios(10, 262, fragmento=True)))
        self.assertEqual(info["socios_filas_respuesta"], 10)
        self.assertEqual(info["socios_rows"], 10)
        serializado = json.dumps(info)
        for privado in ("TOKEN_PRIVADO", "PERSONA_PRIVADA", "SOCIO FICTICIO",
                        "NO_GUARDAR_CURP", "NO_GUARDAR_NACIMIENTO", URL):
            self.assertNotIn(privado, serializado)

    def test_respeta_origen_y_fuentes_conocidas(self):
        self.assertIsNone(solicitud(peticion("", url="https://otro.example/siger2/")))
        self.assertIsNone(solicitud(peticion("", fuente="formValores:revisarPago")))

    def test_lee_filas_de_empresas_del_xml_original(self):
        xml = ('<partial-response><changes><update id="' + EMPRESAS + '"><![CDATA['
               '<table><tbody id="' + EMPRESAS + '_data"><tr><td></td><td>001</td>'
               '<td>EMPRESA FICTICIA</td><td>OFICINA</td></tr></tbody></table>'
               '<script>rowCount:57</script>]]></update></changes></partial-response>')
        info = resumen_xml(xml)
        self.assertEqual(info["empresas_filas_respuesta"], 1)
        self.assertEqual(info["empresas_total_anunciado"], 57)
        self.assertEqual(filas_xml(xml, EMPRESAS)[0][1], "001")

    def test_rechaza_respuesta_ambigua_y_redirect(self):
        with self.assertRaises(ValueError):
            filas_xml('<partial-response><redirect url="login"/></partial-response>', SOCIOS)
        xml = respuesta_socios(1, 1)
        duplicada = xml.replace("</changes>", xml[xml.index("<update"):xml.index("</update>")+9] + "</changes>")
        with self.assertRaises(ValueError):
            filas_xml(duplicada, SOCIOS)


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from openpyxl import load_workbook
from core import preparar
from nomina import (Resultado, analizar_respuesta, preparar_nombres, es_respuesta,
                    exportar_nomina, API)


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


if __name__ == "__main__":
    unittest.main()

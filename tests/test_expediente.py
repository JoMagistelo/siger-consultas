"""Clasificación y seguridad de carga de expedientes, sin datos reales."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import fitz
from cedula import Evaluacion
from cedula_pdf import HDG, RCE
from expediente import Documento, clasificar_lote, identificar, verificar_complemento
from windows_expediente_drop import expediente_drop_paths, drop_window_geometry
from test_cedula import plantilla_sintetica, evaluacion_sintetica

class TestExpediente(unittest.TestCase):
    def test_excel_se_reconoce_por_estructura_no_nombre(self):
        with TemporaryDirectory() as tmp:
            a=Path(tmp)/"archivo_1.xlsx"
            b=Path(tmp)/"archivo_2.xlsm"
            plantilla_sintetica(a)
            evaluacion_sintetica(b)
            self.assertEqual(identificar(a).tipo,"template")
            self.assertEqual(identificar(b).tipo,"evaluation")

    def test_hdg_escaneada_ocr_una_vez_y_sin_nombre_especial(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"imagen.pdf"
            doc=fitz.open();doc.new_page();doc.save(p);doc.close()
            with patch("expediente._ocr") as unused:
                calls=[]
                def ocr(page):
                    calls.append(page.number)
                    return ("Nombre(s): Persona Primer apellido: Ejemplo Segundo apellido: Prueba\n"
                            "CURP: EAPP000101HMCRRR00 RFC: EAPP000101ABC\n"
                            "Estado civil: Casado(a)\nUnidad administrativa: Área de prueba\n"
                            "Nombre del puesto o cargo: Puesto de prueba")
                d=identificar(p,ocr=ocr)
                self.assertEqual(d.tipo,"hdg")
                self.assertEqual(calls,[0])
                self.assertEqual(d.datos.datos["Estado civil"],"Casado(a)")
                unused.assert_not_called()

    def test_archivos_duplicados_y_desconocidos(self):
        def lector(p):
            if p.suffix == ".txt":
                raise ValueError("No compatible")
            return Documento("hdg",p,HDG())
        docs,errors=clasificar_lote(["x.pdf","x.pdf","y.pdf","otro.txt"],lector=lector)
        self.assertEqual(docs,{})
        self.assertEqual(len(errors),2)

    def test_positiva_identidad_y_rechazo_si_faltan_identificadores(self):
        e=Evaluacion(personales={"Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba"})
        verificar_complemento(e,"hdg",HDG(datos=dict(e.personales)))
        verificar_complemento(e,"rce",RCE(nombre="Ejemplo Prueba Persona"))
        for kind, d in (("hdg",HDG(datos={"Área":"Otra"})),("rce",RCE()),
                        ("rce",RCE(nombre="Otra Persona"))):
            with self.assertRaises(ValueError):
                verificar_complemento(e,kind,d)

    def test_drop_filtros_y_margen_dpi(self):
        with TemporaryDirectory() as tmp:
            files=[Path(tmp)/x for x in ("CÉDULA.xlsx","evaluacion.XLSM","datos.pdf","otro.txt")]
            for f in files: f.touch()
            self.assertEqual(len(expediente_drop_paths([*files,files[0]])),3)
        self.assertEqual(drop_window_geometry(1200,800,10,20,1.5),(22,751,1176,57))

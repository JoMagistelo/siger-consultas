"""Pruebas de regresión con documentos y registros íntegramente ficticios."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from openpyxl import load_workbook
from openpyxl.worksheet.table import Table
from cedula import Evaluacion, mapear, exportar, revisar_resultado_vinculo
from cedula_pdf import HDG, RCE, Credito, conciliar, parse_hdg, civil, _summary, _details
from nomina import Resultado
from test_cedula import plantilla_sintetica


class TestComplementos(unittest.TestCase):
    def setUp(self):
        self.ev = Evaluacion(personales={"Nombre(s)":"Persona", "Apellido Paterno":"Ejemplo",
            "Apellido Materno":"Prueba", "Estado civil":"Persona Divorciada"}, secciones={
            "Pasivos financieros":[{"Tipo":"Tarjeta de crédito", "Institución":"Banco Mercantil del Norte",
                                   "Últimos 4 dígitos":"1111", "Saldo final":100}],
            "Vehículos":[{"Marca":"Marca", "Fecha de adquisición":datetime(2021,1,2)},
                         {"Marca":"Moto", "Fecha de adquisición":"2023-03-04 00:00:00"}]})

    def test_hdg_catalogo_y_prioridad(self):
        doc = parse_hdg("""Nombre(s): Persona Primer apellido: Ejemplo Segundo apellido: Prueba
CURP: EAPP000101HMCRRR00 RFC: EAPP000101ABC
Estado civil: Casado(a) No. Dependientes
No. celular (+52): Correo electrónico institucional:
5550001111 institucional@ejemplo.test
Tel. particular: Correo electrónico personal:
5550002222 personal@ejemplo.test
Escolaridad Documento Cédula profesional
Título Licenciatura 1234567
Título Maestría 7654321
Institución o entidad: Unidad administrativa:
Secretaría Anticorrupción y Buen Gobierno Unidad de ejemplo
Nombre del puesto o cargo: Cargo de prueba
Nivel jerárquico""")
        self.assertEqual(doc.cedulas, ["1234567","7654321"])
        self.assertEqual(doc.datos["correo personal"],"personal@ejemplo.test")
        self.assertEqual(doc.datos["Celular personal"],"5550001111")
        self.assertEqual(doc.datos["Área"],"Unidad de ejemplo")
        self.assertEqual(doc.datos["Puesto"],"Cargo de prueba")
        self.assertEqual(doc.datos["RFC"],"EAPP000101ABC")
        self.assertEqual(doc.datos["CURP"],"EAPP000101HMCRRR00")
        data=conciliar(self.ev,doc)
        self.assertEqual(data.personales["Estado civil"],"Casado(a)")
        self.assertEqual(data.personales["Motivo"],"Prueba Piloto")
        self.assertIsNone(data.personales["Día de evaluación 1"])
        self.assertEqual(civil("Persona divorciada"),"Divorciado(a)")

    def test_conciliacion_activos_cerrados_y_reposicion(self):
        report=RCE([Credito("BANORTE","00001111","TARJETA DE CRÉDITO",False,"01/2023",0,True),
                    Credito("BANORTE","00002222","TARJETA DE CRÉDITO",True,"01/2023",200),
                    Credito("BBVA","00003333","TARJETA DE CRÉDITO",True,"02/2024",0),
                    Credito("BBVA","00004444","TARJETA DE CRÉDITO",True,"02/2024",30),
                    Credito("HSBC","00005555","TARJETA DE CRÉDITO",False,"05/2020",0)],
                   "Persona Ejemplo Prueba")
        data=conciliar(self.ev,rce=report)
        rows=mapear(data)["Cuentas Bancarias"]
        self.assertEqual(len(rows),3)
        self.assertIn("01/2023",rows[0]["Observacion"])
        self.assertIn("reposici",rows[0]["Observacion"])
        self.assertEqual(rows[0]["Saldo al Corte"],100)
        self.assertEqual(rows[1]["Saldo al Corte"],0)
        self.assertIn("No reportado",rows[1]["Observacion"])
        self.assertEqual(len(self.ev.secciones["Pasivos financieros"]),1)

    def test_rce_columnas_apertura_y_saldo(self):
        lines=[(48,100,"BANORTE"),(201,100,"00001111"),(289,100,"TARJETA DE CRÉDITO"),(400,101,"ACTIVO")]
        summary=_summary(lines)
        detail=[(48,175,"BANORTE"),(48,181,"00001111"),(48,188,"TARJETA DE CRÉDITO"),
                (134,188,"ENE-23"),(158,188,"NOV-26"),(316,188,"1,000"),(213,188,"MX")]
        c=_details(detail,summary)["00001111"]
        self.assertEqual((c.apertura,c.saldo,c.activo),("01/2023",1000,True))

    def test_rechazo_expediente_distinto(self):
        with self.assertRaises(ValueError):
            conciliar(self.ev, rce=RCE(nombre="Otra Persona Diferente"))

    def test_nomina_nombre_reordenado(self):
        name="Persona Ejemplo Prueba"
        resp=Resultado("PERSONA EJEMPLO PRUEBA","ENCONTRADO",1,
            [{"nombre":"Ejemplo Prueba Persona","institution":"Inst","puesto":"Cargo"}],fecha="2026-12-16")
        _,c=revisar_resultado_vinculo(name,resp)
        self.assertEqual(len(c),1)
        ev=Evaluacion(secciones={"Referencias":[{"Nombre":name,"Tipo de referencia":"Personal"}]})
        self.assertEqual(mapear(ev,cargos={0:c[0]})["Vínculos"][0]["Puesto actual"],"Cargo")

    def test_excel_fechas_tipo_y_academica(self):
        with TemporaryDirectory() as d:
            tpl=Path(d)/"plantilla.xlsx"; out=Path(d)/"salida.xlsx"
            plantilla_sintetica(tpl)
            w=load_workbook(tpl); sh=w.active
            for i,h in enumerate(("Nivel","Profesion","Estatus","Cedula","Institucion","Fuente(s)","Observaciones"),22):
                sh.cell(3,i,h)
            sh.add_table(Table(displayName="TrayAcad",ref="V3:AB5"))
            sh["V4"]="Dato Anterior"
            for i,h in enumerate(("Sector","Emp-Inst","Puesto","F-Ini","F-Fin","Sueldo","Fuente(s)","Observaciones"),33):
                sh.cell(3,i,h)
            sh.add_table(Table(displayName="TrayLab",ref="AG3:AN5"))
            sh["AG4"]="Dato anterior"
            w.save(tpl); w.close()
            data=conciliar(self.ev,HDG(cedulas=["1234567","7654321"]))
            exportar(tpl,out,data)
            w=load_workbook(out); sh=w.active
            self.assertEqual(sh["CU4"].value,"Automóvil")
            self.assertEqual(sh["CU5"].value,"Motocicleta")
            self.assertEqual(sh["DC4"].number_format,"dd/mm/yyyy")
            self.assertEqual(sh["DC5"].number_format,"dd/mm/yyyy")
            self.assertEqual(sh["Y4"].value,"1234567")
            self.assertEqual(sh["Y5"].value,"7654321")
            self.assertIsNone(sh["V4"].value)
            self.assertIsNone(sh["AG4"].value)
            w.close()

"""Pruebas de regresión con documentos y registros íntegramente ficticios."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from openpyxl import load_workbook
from openpyxl.worksheet.table import Table
from cedula import Evaluacion, mapear, exportar, revisar_resultado_vinculo
from cedula_pdf import HDG, RCE, Credito, conciliar, parse_hdg, civil, es_rce, _summary, _details, leer_rce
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

    def test_telefono_particular_sin_numero_es_ausencia_explicita(self):
        h=parse_hdg("Tel. particular: Correo electrónico personal:\ns/n ejemplo@correo.test")
        self.assertNotIn("teléfono de casa",h.datos)
        self.assertNotIn("HDG: no se pudo verificar teléfono de casa.",h.avisos)
        self.assertEqual(h.datos["correo personal"],"ejemplo@correo.test")

    def test_hdg_capa_texto_con_saltos_vacios_y_columnas(self):
        h = parse_hdg("""No. celular (+52):                   Correo electrénico institucional:

  5550001111                              institucional@ejemplo.test

Tel. particular:                          Correo electrénico personal:

                                           5550002222.personal@correo.test

Escolaridad (llene la tabla)
9998887776
Institucién o entidad:                     Unidad administrativa:
Secretaria Anticorrupcién y Buen Gobierno   Unidad de ejemplo
Nombre del puesto o cargo: Cargo de prueba""")
        self.assertEqual(h.datos["Celular personal"], "5550001111")
        self.assertEqual(h.datos["correo personal"], "5550002222.personal@correo.test")
        self.assertNotIn("teléfono de casa", h.datos)
        self.assertEqual(h.datos["Área"], "Unidad de ejemplo")
        data = conciliar(self.ev, h)
        self.assertEqual(data.personales["Celular personal"], "5550001111")
        self.assertEqual(data.personales["correo personal"], "5550002222.personal@correo.test")

    def test_hdg_contactos_vacios_no_toman_datos_de_otra_fila(self):
        h = parse_hdg("""No. celular (+52): Correo electrónico institucional:

5550001111@institucional.test

Tel. particular: Correo electrónico personal:

Escolaridad
5550002222
otro@ejemplo.test""")
        self.assertNotIn("Celular personal", h.datos)
        self.assertNotIn("teléfono de casa", h.datos)
        self.assertNotIn("correo personal", h.datos)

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

    def test_hdg_estado_civil_sin_seleccionar_conserva_cse(self):
        h = parse_hdg("Estado civil: Seleccione No. Dependientes económicos: (2)\nCónyuge: No")
        self.assertNotIn("Estado civil", h.datos)
        self.assertIn("HDG: Estado civil sin seleccionar en el documento.", h.avisos)
        self.ev.personales["Estado civil"] = "Persona Divorciada"
        data = conciliar(self.ev, h)
        self.assertEqual(data.personales["Estado civil"], "Divorciado(a)")
        self.assertTrue(any("se conserva el estado civil de la CSE" in a for a in data.avisos))

    def test_mi_buro_no_identifica_marca_suelta_ni_acepta_sin_resumen(self):
        import fitz
        from expediente import identificar
        title = "MI BURÓ Personas Físicas"
        self.assertFalse(es_rce(title))
        header = ("MI BURÓ Personas Físicas\nFecha de Consulta\nFolio de Consulta\n"
                  "DATOS GENERALES\nNombre: Persona Ejemplo Prueba\n"
                  "Fecha de Nacimiento: 01-ENE-2000 RFC: EAPP000101ABC")
        self.assertTrue(es_rce(header))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"sin_resumen.pdf"
            doc = fitz.open()
            page = doc.new_page()
            page.insert_text((20,30), header)
            doc.save(path)
            doc.close()
            with self.assertRaisesRegex(ValueError, "resumen"):
                identificar(path)

    def test_rce_columnas_apertura_y_saldo(self):
        lines=[(48,100,"BANORTE"),(201,100,"00001111"),(289,100,"TARJETA DE CRÉDITO"),(400,101,"ACTIVO")]
        summary=_summary(lines)
        detail=[(48,175,"BANORTE"),(48,181,"00001111"),(48,188,"TARJETA DE CRÉDITO"),
                (134,188,"ENE-23"),(158,188,"NOV-26"),(316,188,"1,000"),(213,188,"MX")]
        c=_details(detail,summary)["00001111"]
        self.assertEqual((c.apertura,c.saldo,c.activo),("01/2023",1000,True))

    def test_rce_pdf_margenes_distintos_y_cuenta_partida(self):
        import fitz
        from expediente import identificar, verificar_complemento
        # Regresión de dos geometrías, generadas con datos ficticios.
        for width, height, bank_x, acc_x, open_x, balance_x, status_x in (
                (612, 792, 48, 201, 134, 318, 400),
                (800, 1100, 32, 194, 122, 310, 406)):
            with self.subTest(width=width), TemporaryDirectory() as tmp:
                p = Path(tmp)/"reporte.pdf"
                doc = fitz.open()
                scale = width / 612
                def put(page, x, y, value):
                    page.insert_text((x*scale, y*scale), value, fontsize=7*scale)
                page = doc.new_page(width=width, height=height)
                if width == 800:
                    put(page, 15, 12, "MI BURÓ")
                    put(page, 125, 12, "Personas Físicas")
                    put(page, 350, 12, "Fecha de Consulta")
                    put(page, 350, 23, "Folio de Consulta")
                    put(page, 15, 25, "DATOS GENERALES")
                    put(page, 310, 35, "Fecha de Nacimiento: 01-ENE-2000")
                    put(page, 15, 46, "RFC: EAPP000101ABC")
                else:
                    put(page, 15, 20, "REPORTE DE CRÉDITO ESPECIAL")
                put(page, 15, 35, "Nombre: Persona Ejemplo Prueba")
                put(page, 15, 70, "RESUMEN DE CRÉDITOS")
                for i, (account, status) in enumerate((("00001111", "ACTIVO"), ("ABCD1234XY", "CERRADO"))):
                    y = 100 + i * 50
                    put(page, bank_x, y, "BANCO FICTICIO")
                    put(page, acc_x, y, account[:8])
                    if len(account)>8:
                        put(page, acc_x, y+8, account[8:])
                        put(page, bank_x-15, y+16, "2.")
                    put(page, 290, y, "TARJETA DE CRÉDITO")
                    put(page, status_x, y, status)
                    put(page, bank_x, y+20, "Actualizado:")
                    put(page, acc_x, y+20, "Saldo actual:")
                page = doc.new_page(width=width, height=height)
                put(page, 15, 30, "DETALLE DE CRÉDITOS")
                put(page, open_x, 65, "Apertura")
                put(page, 208, 65, "Moneda")
                put(page, balance_x, 65, "Saldo")
                for i, account in enumerate(("00001111", "ABCD1234XY")):
                    y = 100 + i * 80
                    put(page, bank_x, y, "BANCO FICTICIO")
                    put(page, bank_x, y+7, account)
                    put(page, bank_x, y+14, "TARJETA DE CRÉDITO")
                    put(page, open_x, y+14, "ENE-23")
                    put(page, open_x+26, y+14, "NOV-26")
                    put(page, 213, y+14, "MX")
                    put(page, balance_x, y+14, "1,000" if not i else "0")
                doc.save(p)
                doc.close()
                report = leer_rce(p)
                self.assertEqual(len(report.creditos), 2)
                if width == 800:
                    self.assertEqual(report.rfc, "EAPP000101ABC")
                    self.assertEqual(report.nacimiento, "2000-01-01")
                self.assertEqual(report.creditos[1].cuenta, "ABCD1234XY")
                self.assertEqual(report.creditos[1].banco, "BANCO FICTICIO")
                self.assertEqual([(c.activo,c.apertura,c.saldo,c.moneda) for c in report.creditos],
                    [(True,"01/2023",1000,"MX"),(False,"01/2023",0,"MX")])
                self.assertFalse(report.avisos)
                identified = identificar(p)
                self.assertEqual(identified.tipo, "rce")
                verificar_complemento(self.ev, "rce", identified.datos)
                rows = mapear(conciliar(self.ev,rce=identified.datos))["Cuentas Bancarias"]
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[-1]["Ultimos 4 digitos"], "1111")

    def test_resumen_parcial_no_se_valida(self):
        rows = [(32,100,"BANCO FICTICIO"),(194,100,"12345678"),
                (290,100,"TARJETA DE CRÉDITO"),(406,100,"ACTIVO"),
                (32,160,"BANCO FICTICIO"),(406,160,"ACTIVO")]
        with self.assertRaisesRegex(ValueError, "fila del resumen"):
            _summary(rows)

    def test_declaracion_incompleta_no_afirma_omision(self):
        self.ev.avisos.append("Pasivos financieros: 2 declarados y 1 registros con datos.")
        report = RCE([Credito("BANCO FICTICIO","98765432","TARJETA DE CRÉDITO",True,
                             "03/2023",100,moneda="MX")])
        note = mapear(conciliar(self.ev,rce=report))["Cuentas Bancarias"][-1]["Observacion"]
        self.assertIn("declaración de pasivos está incompleta", note)
        self.assertNotIn("No reportado", note)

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

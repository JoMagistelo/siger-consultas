"""Casos sintéticos; nunca incorporar expedientes ni fotos reales al repositorio."""
from datetime import datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from PIL import Image
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table
from openpyxl.utils import get_column_letter
from openpyxl.drawing.spreadsheet_drawing import TwoCellAnchor, OneCellAnchor, AnchorMarker
from openpyxl.drawing.image import Image as ExcelImage
from openpyxl.utils.units import pixels_to_EMU
from cedula import (extraer, mapear, exportar, validar_plantilla, buscar_foto, url_foto,
                    normalizar, TABLAS, PERSONALES, Evaluacion, CargoVinculo,
                    plan_vinculos, revisar_resultado_vinculo, FORMATO_CONTABLE, texto_campo,
                    metadatos_homologados)
from nomina import Resultado


def evaluacion_sintetica(path):
    w = Workbook()
    s = w.active
    s.title = "Entorno Social"
    e = w.create_sheet("Datos Económicos")
    w.create_sheet("Combos")
    for cell, value in {"B6":"DATOS DE IDENTIFICACIÓN", "D299":"Tipo de referencia",
        "AK10":"NOMBRE FICTICIO", "G10":"EJEMPLO", "V10":"PRUEBA", "BB13":"Soltero",
        "E45":"HIJO FICTICIO", "AG45":5, "AN45":"Sí", "AV45":"No",
        "B70":"Padre", "G70":"PADRE FICTICIO", "AS70":"No",
        "B72":"Madre", "G72":"MADRE FICTICIA", "E81":"HERMANO FICTICIO", "AV81":"Docente",
        "E107":"DEPENDIENTE FICTICIO", "AN107":"Otra relación", "AV107":"Sí",
        "D301":"Personal", "L301":"REFERENCIA FICTICIA", "AK301":"Amistad", "AR301":"0000000000",
        "J327":datetime(2020,1,1), "J329":"Descripción sintética", "J333":"Declarado"}.items():
        s[cell] = value
    for cell,value in {"B107":"Inmuebles:", "B301":"Vehículos:", "AD461":"Institución",
        "AD557":"Institución", "E111":"Casa", "R111":"Persona evaluada", "G113":"UBICACIÓN FICTICIA",
        "AZ111":.5, "K115":100, "Z115":50, "O117":"TRANSMISOR FICTICIO", "AR117":12345,
        "L119":datetime(2021,1,2), "BB119":"Compraventa (Crédito)", "K121":1000,
        "F305":"MARCA FICTICIA", "Y305":"SUBMARCA FICTICIA", "AQ305":2022,
        "AR307":67890, "O307":"TRANSMISOR FICTICIO", "BB309":"Compraventa (Contado)",
        "L309":datetime(2022,2,2), "H464":12, "T464":"Cuenta", "AE464":"BANCO FICTICIO", "AT464":0,
        "H560":"0042", "T560":"Crédito", "AE560":"BANCO FICTICIO", "AT560":500}.items():
        e[cell] = value
    w.save(path)
    w.close()


def plantilla_sintetica(path, capacity=2):
    w = Workbook()
    s = w.active
    s.title = "Datos Identificados"
    w.create_sheet("Otro formato")["A1"] = "=1+1"
    s["C3"] = "Fotografía"
    s["Q4"], s["R4"] = "col1", "col2"
    for i,label in enumerate(PERSONALES,5):
        s[f"P{i}"] = label
    s.add_table(Table(displayName="DatosGen", ref="Q4:R20"))
    for (name, headers), col in zip(TABLAS.values(), (45,72,84,99)):
        for i,key in enumerate(headers):
            s.cell(3, col+i, key)
        ref = f"{get_column_letter(col)}3:{get_column_letter(col+len(headers)-1)}{3+capacity}"
        s.add_table(Table(displayName=name, ref=ref))
    w.save(path)
    w.close()


class TestCedula(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source, self.template, self.output = (self.root/p for p in ("eval.xlsx","formato.xlsx","salida.xlsx"))
        evaluacion_sintetica(self.source)
        plantilla_sintetica(self.template)

    def tearDown(self):
        self.tmp.cleanup()

    def test_extract_and_mapping(self):
        result = extraer(self.source)
        self.assertEqual(result.personales["Apellido Paterno"], "EJEMPLO")
        self.assertIsNone(result.personales["CURP"])
        rows = mapear(result)
        self.assertEqual(len(rows["Vínculos"]), 6)
        self.assertEqual(rows["Vínculos"][5]["Tipo Relación"], "Personal")
        self.assertEqual(rows["Vínculos"][5]["Especifique"], "Amistad")
        self.assertIn("0000000000", rows["Vínculos"][5]["Observaciones"])
        self.assertEqual(rows["Vínculos"][0]["Especifique"], "Hijo(a)")
        self.assertIn("Edad: 5", rows["Vínculos"][0]["Observaciones"])
        self.assertEqual(rows["Cuentas Bancarias"][0]["Ultimos 4 digitos"], "0012")
        self.assertEqual(rows["Cuentas Bancarias"][0]["Tipo"], "Cuenta")
        self.assertIsNone(rows["Cuentas Bancarias"][0]["Observacion"])
        self.assertEqual(rows["Cuentas Bancarias"][0]["Saldo al Corte"], 0)
        self.assertEqual(rows["Cuentas Bancarias"][1]["Ultimos 4 digitos"], "0042")
        self.assertEqual(rows["Bienes inmuebles"][0]["Transmisor"], "TRANSMISOR FICTICIO")
        self.assertEqual(rows["Bienes inmuebles"][0]["Forma de pago"], "Crédito")
        self.assertEqual(rows["Vehículos"][0]["Año"], 2022)
        self.assertEqual(rows["Vehículos"][0]["Modelo"], "SUBMARCA FICTICIA")
        self.assertTrue(any(r.get("Motivo y descripción") for r in result.secciones["Situación jurídica"]))

    def test_export_copy_expands_and_preserves(self):
        self.assertEqual(validar_plantilla(self.template), [])
        before = self.template.read_bytes()
        result = extraer(self.source)
        result.personales["RFC"] = "=NO_EJECUTAR()"
        image = BytesIO()
        Image.new("RGB", (20,30), "white").save(image, "PNG")
        exportar(self.template,self.output,result,image.getvalue())
        self.assertEqual(self.template.read_bytes(),before)
        w=load_workbook(self.output)
        s=w["Datos Identificados"]
        self.assertEqual(s["Q5"].value,"NOMBRE FICTICIO")
        self.assertEqual(s["Q10"].data_type,"s")
        self.assertEqual(s.tables["Vinculos"].ref,"AS3:BC9")
        self.assertEqual(s["CH4"].number_format,"0.0%")
        self.assertEqual(s["BY4"].value,0)
        self.assertEqual(s["BY4"].number_format, FORMATO_CONTABLE)
        self.assertEqual(s["BV4"].value,"0012")
        self.assertEqual(w["Otro formato"]["A1"].value,"=1+1")
        self.assertEqual(len(s._images),1)
        w.close()
        with self.assertRaises(ValueError):
            exportar(self.template,self.template,result)

    def test_terminacion_residual_oculta_no_crea_cuenta_ficticia(self):
        w=load_workbook(self.source)
        e=w["Datos Económicos"]
        e["BB458"]=1
        e["H470"]="9999"
        e.row_dimensions[470].hidden=True
        w.save(self.source)
        w.close()
        ev=extraer(self.source)
        self.assertEqual(len(ev.secciones["Activos financieros"]),1)
        self.assertNotIn("9999",[r["Últimos 4 dígitos"] for r in ev.secciones["Activos financieros"]])
        self.assertTrue(any("sólo terminación de cuenta" in a for a in ev.avisos))

    def test_filas_ocultas_y_filtros_no_esconden_bienes_ni_vehiculos(self):
        ev = extraer(self.source)
        ev.secciones["Vehículos"].append(dict(ev.secciones["Vehículos"][0], Marca="SEGUNDO AUTO"))
        ev.secciones["Inmuebles"].append(dict(ev.secciones["Inmuebles"][0], Tipo="Terreno"))
        ev.secciones["Activos financieros"].append({"Tipo":"Nómina", "Institución":"BANCO PRUEBA",
            "Últimos 4 dígitos":"0001", "Saldo final":12345.67, "Observación":"Declaración de prueba"})
        w = load_workbook(self.template)
        sh = w["Datos Identificados"]
        sh.row_dimensions[4].hidden = True
        sh.row_dimensions[5].hidden = True
        sh.row_dimensions[20].hidden = True
        sh.tables["Tabla2"].autoFilter.add_filter_column(0, ["Sin coincidencia"])
        sh.tables["Tabla8"].autoFilter.add_filter_column(1, ["Sin coincidencia"])
        w.save(self.template)
        w.close()
        exportar(self.template, self.output, ev)
        w = load_workbook(self.output)
        try:
            sh = w["Datos Identificados"]
            self.assertFalse(sh.row_dimensions[4].hidden)
            self.assertFalse(sh.row_dimensions[5].hidden)
            self.assertTrue(sh.row_dimensions[20].hidden)
            self.assertEqual(sh["CF4"].value, "Casa")
            self.assertEqual(sh["CF5"].value, "Terreno")
            self.assertEqual(sh["CV4"].value, "MARCA FICTICIA")
            self.assertEqual(sh["CV5"].value, "SEGUNDO AUTO")
            self.assertEqual(sh["BT5"].value, "Nómina")
            self.assertEqual(sh["BY5"].value, 12345.67)
            self.assertEqual(sh["BY5"].number_format, FORMATO_CONTABLE)
            self.assertIn("Declaración de prueba", sh["CB5"].value)
            self.assertEqual(sh["BV5"].value, "0001")
            self.assertEqual(sh["CL4"].number_format, FORMATO_CONTABLE)
            self.assertEqual(sh["DA4"].number_format, FORMATO_CONTABLE)
            self.assertFalse(sh.tables["Tabla2"].autoFilter.filterColumn)
            self.assertFalse(sh.tables["Tabla8"].autoFilter.filterColumn)
        finally:
            w.close()

    def test_foto_no_hereda_ancla_deformada_de_plantilla(self):
        w = load_workbook(self.template)
        sh = w["Datos Identificados"]
        old = BytesIO()
        Image.new("RGB", (149, 186), "white").save(old, "PNG")
        img = ExcelImage(old)
        img.anchor = TwoCellAnchor(_from=AnchorMarker(col=2, row=4),
                                   to=AnchorMarker(col=9, row=25))
        sh.add_image(img)
        w.save(self.template)
        w.close()
        portrait = BytesIO()
        Image.new("RGB", (200, 300), "red").save(portrait, "PNG")
        ev=extraer(self.source)
        exportar(self.template, self.output, ev, portrait.getvalue())
        w=load_workbook(self.output)
        try:
            picture=w["Datos Identificados"]._images[0]
            self.assertIsInstance(picture.anchor, OneCellAnchor)
            self.assertEqual((picture.anchor.ext.cx, picture.anchor.ext.cy),
                             (pixels_to_EMU(149), pixels_to_EMU(186)))
            with Image.open(BytesIO(picture._data())) as im:
                self.assertEqual(im.size, (149,186))
                self.assertEqual(im.getpixel((0, 0)), (255,255,255))
                self.assertEqual(im.getpixel((74, 93)), (255,0,0))
        finally:
            w.close()

    def test_formato_visual_de_montos_no_modifica_identificadores(self):
        self.assertEqual(texto_campo("Saldo al Corte", 1652650.33), "$1,652,650.33")
        self.assertEqual(texto_campo("Valor", 0), "$0.00")
        self.assertEqual(texto_campo("abonos", None), "")
        self.assertEqual(texto_campo("Ultimos 4 digitos", "0012"), "0012")
        self.assertEqual(texto_campo("Año", 2022), "2022")
        self.assertEqual(texto_campo("%", .5), "50.0%")

    def test_metadatos_agrupados_conservan_origen_y_dependencia_trivalente(self):
        ev = extraer(self.source)
        ev.secciones["Hermanos"].append({"Nombre": "HERMANO SIN RESPUESTA", "Dependiente": None})
        raw = mapear(ev)
        m = metadatos_homologados(ev)
        for title in ("Hijos", "Padres", "Hermanos", "Dependientes económicos",
                      "Activos financieros", "Pasivos financieros"):
            self.assertNotIn(title, m)
        familia = m["Estructura familiar"]
        self.assertEqual(len(familia), 6)
        self.assertEqual(familia[0]["Relación"], "Hijo(a)")
        self.assertIs(familia[0]["Dependiente económico"], True)
        self.assertEqual(familia[0]["Edad"], 5)
        self.assertIs(familia[1]["Dependiente económico"], False)
        self.assertEqual(familia[1]["Relación"], "Padre")
        self.assertIsNone(familia[4]["Dependiente económico"])
        self.assertIs(familia[-1]["Dependiente económico"], True)
        self.assertEqual(familia[-1]["Habita en domicilio"], "Sí")
        self.assertEqual(texto_campo("Dependiente económico", True), "☑ Sí")
        self.assertEqual(texto_campo("Dependiente económico", False), "☐ No")
        self.assertIn("No declarado", texto_campo("Dependiente económico", None))
        cuentas = m["Activos y pasivos financieros"]
        self.assertEqual([r["Naturaleza"] for r in cuentas], ["Activo", "Pasivo"])
        self.assertEqual(cuentas[0]["Saldo final"], 0)
        self.assertEqual(cuentas[1]["Últimos 4 dígitos"], "0042")
        self.assertEqual(mapear(ev), raw)  # sólo se agrupó la presentación

    def test_nombre_normalizado_and_photo(self):
        self.assertEqual(normalizar("  PEÑA  ÁGUILA "),"peña aguila")
        self.assertEqual(url_foto("99012345"), "https://fotos.buengobierno.gob.mx/f16om03/12345.jpg")
        family = {"Nombre(s)":"NÓMBRE FICTICIO", "Apellido Paterno":"EJEMPLO", "Apellido Materno":"PRUEBA"}
        mock_match = {"nombre":"Nombre Ficticio", "paterno":"Ejemplo", "materno":"Prueba",
                      "nopersonal":"99012345", "despuesto":"Cargo ficticio"}
        image=BytesIO()
        Image.new("RGB", (20,30),"white").save(image,"JPEG")
        calls=[]
        def get(url,accept,limit):
            calls.append(url)
            return json.dumps([mock_match]).encode() if "sps/" in url else image.getvalue()
        img, match, _ = buscar_foto(family,get)
        self.assertTrue(img.startswith(b"\x89PNG"))
        self.assertEqual(match["nopersonal"],"99012345")
        self.assertIn("nombre%20ficticio/ejemplo/prueba/00000000/%20/",calls[0])
        self.assertEqual(len(calls),2)
        calls.clear()
        def homonimos(url,accept,limit):
            calls.append(url)
            return json.dumps([mock_match,dict(mock_match,nopersonal="99012346")]).encode()
        self.assertIsNone(buscar_foto(family,homonimos)[0])
        self.assertEqual(len(calls),1)
        self.assertIsNone(buscar_foto(family,lambda *a: b"[]")[0])
        self.assertIsNone(buscar_foto({"Nombre(s)":"NOMBRE"},lambda *a: self.fail("No debe consultar"))[0])

    def test_plan_vinculos_deduplica_y_omite_nombres_no_validos(self):
        ev = Evaluacion(secciones={
            "Referencias": [{"Nombre": "  Nombre Ficticio Pérez ", "Teléfono": "0000000000"},
                            {"Nombre": "No aplica"}, {"Nombre": "SOLO"}],
            "Hijos": [{"Nombre": "MENOR FICTICIO", "Edad": 5},
                      {"Nombre": "ADULTO FICTICIO", "Edad": 21}],
            "Hermanos": [{"Nombre": "NOMBRE FICTICIO PEREZ"}, {"Nombre": "123 456"},
                         {"Nombre": "MENOR FICTICIO"}]})
        self.assertEqual(plan_vinculos(ev), {
            "NOMBRE FICTICIO PEREZ": [2, 5], "ADULTO FICTICIO": [1]})

    def test_candidatos_nomina_exigen_respuesta_completa_y_nombre_exacto(self):
        fecha = "2026-12-16 12:00:00"
        fila = {"nombre": "Nombre Ficticio Peña", "institution": "Institución ficticia",
                "puesto": "Cargo ficticio", "sueldoBruto": 123, "sueldoNeto": 100}
        consulta = "NOMBRE FICTICIO PENA"
        r = Resultado(consulta, "ENCONTRADO", 1, [fila], fecha=fecha)
        estado, candidatos = revisar_resultado_vinculo("NOMBRE FICTICIO PEÑA", r)
        self.assertEqual(candidatos, [CargoVinculo(fila["nombre"], fila["institution"], fila["puesto"], fecha)])
        self.assertNotIn("sueldo", repr(candidatos))
        self.assertIn("confirmación", estado)
        self.assertFalse(revisar_resultado_vinculo("Nombre Ficticio Pena", r)[1])
        self.assertFalse(revisar_resultado_vinculo("Nombre Ficticio Peña",
                         Resultado(consulta, "ENCONTRADO", 2, [fila], fecha=fecha))[1])
        self.assertFalse(revisar_resultado_vinculo("Nombre Ficticio Peña",
                         Resultado(consulta, "ERROR"))[1])
        self.assertIn("Sin coincidencias", revisar_resultado_vinculo("Nombre Ficticio Peña",
                      Resultado(consulta, "SIN RESULTADOS", 0))[0])
        self.assertFalse(revisar_resultado_vinculo("Nombre Ficticio Peña",
                         Resultado("OTRO NOMBRE", "ENCONTRADO", 1, [fila], fecha=fecha))[1])
        self.assertEqual(len(revisar_resultado_vinculo("Nombre Ficticio Peña",
            Resultado(consulta, "ENCONTRADO", 2, [fila, dict(fila, puesto="Otro cargo")], fecha=fecha))[1]), 2)

    def test_cargos_confirmados_aparecen_en_vista_y_excel_sin_alterar_relaciones(self):
        ev = extraer(self.source)
        base = mapear(ev)
        cargo = CargoVinculo("Referencia Ficticia", "INSTITUCION FICTICIA", "CARGO FICTICIO",
                             "2026-12-16 12:00:00")
        menor = CargoVinculo("HIJO FICTICIO", "INST NO", "CARGO NO", cargo.fecha)
        cargos = {5: cargo, 0: menor, 2: cargo}
        rows = mapear(ev, cargos=cargos)
        self.assertEqual(rows["Vínculos"][5]["Institución actual"], cargo.institucion)
        self.assertEqual(rows["Vínculos"][5]["Puesto actual"], cargo.puesto)
        self.assertIn("Nómina APF", rows["Vínculos"][5]["Fuente(s)"])
        self.assertEqual(rows["Vínculos"][5]["Observaciones"], base["Vínculos"][5]["Observaciones"])
        self.assertEqual(rows["Vínculos"][5]["Nombre"], base["Vínculos"][5]["Nombre"])
        self.assertEqual(rows["Vínculos"][:5], base["Vínculos"][:5])
        self.assertEqual(rows["Vehículos"], base["Vehículos"])
        self.assertEqual(mapear(ev), base)
        exportar(self.template, self.output, ev, cargos=cargos)
        w = load_workbook(self.output)
        try:
            sh = w["Datos Identificados"]
            self.assertEqual(sh["AY9"].value, cargo.institucion)
            self.assertEqual(sh["AZ9"].value, cargo.puesto)
            self.assertIn("Nómina APF", sh["BB9"].value)
            self.assertIn("0000000000", sh["BC9"].value)
            self.assertIsNone(sh["AY5"].value)
        finally:
            w.close()


if __name__ == "__main__":
    unittest.main()

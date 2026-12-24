"""Clasificación y seguridad de carga de expedientes, sin datos reales."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import fitz
from cedula import Evaluacion
from cedula_pdf import HDG, RCE, conciliar, IdentidadPendiente, DiscrepanciaRFC, DiscrepanciaCURP, _nacimiento_rce
from expediente import Documento, clasificar_lote, identificar, verificar_complemento, resolver_complementos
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

    def test_reordena_campos_solo_con_corroboracion_y_preserva_fuente(self):
        datos = {"Nombre(s)":"Persona Ficticia","Apellido Paterno":"Ejemplo","Apellido Materno":"De Prueba"}
        ev = Evaluacion(personales={"Nombre(s)":"De Prueba","Apellido Paterno":"Persona Ficticia",
                                   "Apellido Materno":"Ejemplo"}, secciones={"Identificación":[{}]})
        h = HDG(datos={**datos,"RFC":"EAPP000101ABC"})
        r = RCE(nombre="EJEMPLO DE PRUEBA PERSONA FICTICIA",rfc="EAPP000101ABC")
        with self.assertRaises(IdentidadPendiente):
            verificar_complemento(ev,"hdg",h)
        verificar_complemento(ev,"hdg",h,rce=r)
        verificar_complemento(ev,"rce",r,hdg=h)
        result = conciliar(ev,h,r)
        for key,value in datos.items():
            self.assertEqual(result.personales[key],value)
            self.assertEqual(result.secciones["Identificación"][0][key],value)
        self.assertEqual(ev.personales["Nombre(s)"],"De Prueba")
        self.assertIn("corrigió la distribución",result.avisos[0])
        # Un RFC distinto, una palabra distinta o un nombre insuficiente no se aceptan.
        for bad in (RCE(nombre=r.nombre,rfc="EAPP000101XYZ"),
                    RCE(nombre="PERSONA DISTINTA",rfc=r.rfc)):
            with self.assertRaises(ValueError):
                verificar_complemento(ev,"hdg",h,rce=bad)
        with self.assertRaises(ValueError):
            verificar_complemento(ev,"hdg",HDG(datos={**h.datos,"Apellido Materno":"Otra"}),rce=r)
        ev.personales["RFC"]=r.rfc
        verificar_complemento(ev,"hdg",h)  # También vale un RFC literal en la CSE.
        ev.personales["RFC"]="EAPP000101XYZ"
        with self.assertRaises(ValueError):
            verificar_complemento(ev,"hdg",h,rce=r)

    def test_pareja_corroborada_conserva_archivos_validos_y_pendientes(self):
        ev = Evaluacion(personales={"Nombre(s)":"Prueba","Apellido Paterno":"Persona","Apellido Materno":"Ejemplo"})
        h = Documento("hdg",Path("datos.pdf"),HDG(datos={
            "Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba","RFC":"EAPP000101ABC"}))
        r = Documento("rce",Path("credito.pdf"),RCE(nombre="Ejemplo Prueba Persona",rfc="EAPP000101ABC"))
        wrong = Documento("rce",Path("otro.pdf"),RCE(nombre=r.datos.nombre,rfc="EAPP000101XYZ"))
        chosen,pending,errors = resolver_complementos(ev,[h],[])
        self.assertFalse(chosen)
        self.assertIs(pending,h)
        self.assertTrue(errors)
        chosen,pending,errors = resolver_complementos(ev,[pending],[r])
        self.assertEqual(chosen,{"hdg":h,"rce":r})
        self.assertIsNone(pending)
        self.assertFalse(errors)
        chosen,pending,errors = resolver_complementos(ev,[h],[wrong,r])
        self.assertEqual(chosen["rce"],r)
        self.assertEqual(chosen["hdg"],h)
        self.assertTrue(errors)
        chosen,pending,errors = resolver_complementos(ev,[h],[wrong])
        self.assertNotIn("hdg",chosen)
        self.assertIs(pending,h)
        self.assertTrue(errors)

    def test_rce_sin_nombre_aun_puede_corroborarse_por_rfc_hdg(self):
        ev = Evaluacion(personales={"Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba"})
        h = Documento("hdg",Path("datos.pdf"),HDG(datos={**ev.personales,"RFC":"EAPP000101ABC"}))
        r = Documento("rce",Path("credito.pdf"),RCE(rfc="EAPP000101ABC"))
        chosen,pending,errors=resolver_complementos(ev,[h],[r])
        self.assertEqual(chosen,{"hdg":h,"rce":r})
        self.assertIsNone(pending)
        self.assertFalse(errors)

    def test_homoclave_distinta_requiere_confirmacion_y_fecha_corroborada(self):
        ev=Evaluacion(personales={"Nombre(s)":"Prueba","Apellido Paterno":"Persona","Apellido Materno":"Ejemplo"})
        h=Documento("hdg",Path("datos.pdf"),HDG(datos={
            "Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba",
            "RFC":"EAPP000101ABC","CURP":"EAPP000101HMCRRR00"}))
        r=Documento("rce",Path("credito.pdf"),RCE(nombre="Ejemplo Prueba Persona",
                            rfc="EAPP000101ABX",nacimiento="2000-01-01"))
        self.assertEqual(_nacimiento_rce([(320,100,"Fecha de Nacimiento:"),(392,100,"01-ENE-2000")]),"2000-01-01")
        with self.assertRaises(DiscrepanciaRFC):
            verificar_complemento(ev,"hdg",h.datos,rce=r.datos)
        chosen,pending,errors=resolver_complementos(ev,[h],[r])
        self.assertEqual(chosen,{"rce":r})
        self.assertIs(pending,h)
        self.assertTrue(errors)
        verificar_complemento(ev,"hdg",h.datos,rce=r.datos,confirmar_rfc=True)
        verificar_complemento(ev,"rce",r.datos,hdg=h.datos,confirmar_rfc=True)
        data=conciliar(ev,h.datos,r.datos,confirmar_rfc=True)
        self.assertEqual(data.personales["RFC"],h.datos.datos["RFC"])
        self.assertEqual(data.personales["Nombre(s)"],"Persona")
        self.assertTrue(any("confirmada manualmente" in a for a in data.avisos))
        chosen,pending,errors=resolver_complementos(ev,[h],[r],pareja_confirmada=(h.datos,r.datos))
        self.assertEqual(chosen,{"hdg":h,"rce":r})
        self.assertFalse(errors)
        # Confirmar no habilita discrepancias fuera de la regla.
        for invalid in (RCE(nombre=r.datos.nombre,rfc=r.datos.rfc,nacimiento="2001-01-01"),
                        RCE(nombre=r.datos.nombre,rfc="EAPP000101XYZ",nacimiento="2000-01-01"),
                        RCE(nombre="Otro Nombre",rfc=r.datos.rfc,nacimiento="2000-01-01"),
                        RCE(nombre=r.datos.nombre,rfc="OAPP000101ABX",nacimiento="2000-01-01")):
            with self.assertRaises(ValueError):
                verificar_complemento(ev,"hdg",h.datos,rce=invalid,confirmar_rfc=True)

    def test_curp_distintos_requieren_elegir_sin_modificar_fuentes(self):
        original = {"Nombre(s)":"Persona","Apellido Paterno":"Ejemplo","Apellido Materno":"Prueba",
                    "RFC":"EAPP000101ABC","CURP":"EAPP000101HMCRRR00"}
        ev = Evaluacion(personales=dict(original))
        h = Documento("hdg",Path("datos.pdf"),HDG(datos={**original,"CURP":"EAPP000101HMCRRRO0"}))
        r = Documento("rce",Path("credito.pdf"),RCE(nombre="Ejemplo Prueba Persona",rfc=original["RFC"]))
        for rces in ([], [r]):
            chosen,pending,errors = resolver_complementos(ev,[h],rces)
            self.assertNotIn("hdg",chosen)
            self.assertIs(pending,h)
            self.assertTrue(errors)
        with self.assertRaises(DiscrepanciaCURP):
            conciliar(ev,h.datos,r.datos)
        for source, value in (("CSE",original["CURP"]),("HDG",h.datos.datos["CURP"])):
            chosen,pending,errors = resolver_complementos(ev,[h],[r],
                pareja_curp_confirmada=(h.datos,r.datos,source))
            self.assertEqual(chosen,{"hdg":h,"rce":r})
            self.assertIsNone(pending)
            self.assertFalse(errors)
            data = conciliar(ev,h.datos,r.datos,curp_elegida=source)
            self.assertEqual(data.personales["CURP"],value)
            self.assertTrue(any(f"de la {source}" in msg for msg in data.avisos))
        self.assertEqual(ev.personales,original)
        self.assertNotEqual(h.datos.datos["CURP"],original["CURP"])
        for source in (None,"otro", "EAPP000101HMCRRR00"):
            with self.assertRaises(DiscrepanciaCURP):
                conciliar(ev,h.datos,r.datos,curp_elegida=source)
        invalid = HDG(datos={**h.datos.datos,"Apellido Materno":"Otro"})
        with self.assertRaises(ValueError):
            conciliar(ev,invalid,r.datos,curp_elegida="CSE")
        invalid = HDG(datos={**h.datos.datos,"RFC":"EAPP000101XYZ"})
        with self.assertRaises(ValueError):
            conciliar(ev,invalid,r.datos,curp_elegida="CSE")
        invalid_rce = RCE(nombre="Ejemplo Prueba Persona",rfc="EAPP000101XYZ")
        with self.assertRaises(ValueError):
            conciliar(ev,h.datos,invalid_rce,curp_elegida="CSE")
        unverified = Evaluacion(personales={**original,"RFC":None})
        with self.assertRaises(ValueError):
            conciliar(unverified,HDG(datos={**h.datos.datos,"RFC":None}),r.datos,curp_elegida="CSE")
        # Una aceptación previa nunca se aplica a otro documento.
        h2 = Documento("hdg",Path("otro.pdf"),HDG(datos=dict(h.datos.datos)))
        chosen,pending,errors = resolver_complementos(ev,[h2],[r],
            pareja_curp_confirmada=(h.datos,r.datos,"CSE"))
        self.assertIs(pending,h2)
        self.assertNotIn("hdg",chosen)

    def test_drop_filtros_y_margen_dpi(self):
        with TemporaryDirectory() as tmp:
            files=[Path(tmp)/x for x in ("CÉDULA.xlsx","evaluacion.XLSM","datos.pdf","otro.txt")]
            for f in files: f.touch()
            self.assertEqual(len(expediente_drop_paths([*files,files[0]])),3)
        self.assertEqual(drop_window_geometry(1200,800,10,20,1.5),(22,751,1176,57))

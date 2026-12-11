import unittest
from diagnosticar_socios_red import medir_xml

class MedirXmlTests(unittest.TestCase):
    def test_tabla_completa(self):
        xml = """<partial-response><changes><update id="dialogAltaSocio"><![CDATA[
          <table><tbody id="formAltaSocio:tablaSocios_data">
          <tr data-ri="0"><td>FICTICIO</td></tr><tr data-ri="1"><td>FICTICIO</td></tr>
          </tbody></table>]]></update></changes></partial-response>"""
        self.assertEqual(medir_xml(xml), 2)

    def test_actualizacion_cuerpo(self):
        xml = """<partial-response><changes><update id="formAltaSocio:tablaSocios_data"><![CDATA[
          <tr data-ri="10"><td>FICTICIO</td></tr>]]></update></changes></partial-response>"""
        self.assertEqual(medir_xml(xml), 1)

    def test_no_confundir_otras_tablas(self):
        self.assertIsNone(medir_xml('<partial-response><changes><update id="otra"><![CDATA[<tr data-ri="1"/>]]></update></changes></partial-response>'))
        self.assertIsNone(medir_xml("<html/>"))

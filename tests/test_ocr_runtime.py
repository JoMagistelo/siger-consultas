"""El motor auxiliar no requiere instalar PaddleOCR en el entorno de SIGER."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import subprocess
import unittest
from unittest.mock import patch
import ocr_runtime as runtime

class TestRuntime(unittest.TestCase):
    def test_resuelve_python_externo_en_lugar_del_incompatible(self):
        with TemporaryDirectory() as tmp:
            exe=Path(tmp)/"python.exe"
            exe.touch()
            with patch.dict(os.environ,{"SIGER_OCR_PYTHON":str(exe)}), \
                 patch.object(runtime,"_run",return_value=subprocess.CompletedProcess([],0,b"OK",b"")) as probe:
                self.assertEqual(runtime.resolve_python(),exe)
                probe.assert_called_once_with(exe,["--probe"])

    def test_ocr_auxiliar_png_y_json(self):
        result=subprocess.CompletedProcess([],0,json.dumps({"text":"Líneas OCR ficticias"}).encode(),b"")
        with patch.object(runtime,"model_dirs"), patch.object(runtime,"resolve_python",return_value=Path("aux.exe")), \
             patch.object(runtime,"_run",return_value=result) as run:
            self.assertEqual(runtime.leer_png(b"PNG"),"Líneas OCR ficticias")
            run.assert_called_once_with(Path("aux.exe"),["--image"],png=b"PNG",timeout=180)

    def test_error_auxiliar_no_divulga_datos_del_subproceso(self):
        result=subprocess.CompletedProcess([],1,b"",b"DATO PRIVADO")
        with patch.object(runtime,"model_dirs"), patch.object(runtime,"resolve_python",return_value=Path("aux.exe")), \
             patch.object(runtime,"_run",return_value=result):
            with self.assertRaises(ValueError) as error:
                runtime.leer_png(b"PNG")
            self.assertNotIn("DATO PRIVADO",str(error.exception))

    def test_modelos_locales_requieren_archivos_completos(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for model in runtime.MODELOS:
                folder=root/model
                folder.mkdir()
                for f in ("inference.json","inference.yml","inference.pdiparams"):
                    (folder/f).touch()
            with patch.dict(os.environ,{"PADDLEOCR_MODEL_ROOT":str(root)}):
                self.assertEqual(runtime.model_dirs(),tuple(root/m for m in runtime.MODELOS))

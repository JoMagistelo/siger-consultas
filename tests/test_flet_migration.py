"""Pruebas sin acceso al portal: estado de vista y controles Flet."""
import queue
import threading
import unittest
from unittest.mock import Mock

from app_flet import build_workspace, prepare_siger, pending_siger, prepare_nomina, PAGE_SIZE
from core import aplicar_edicion
from dgec_ui import header


class FakeWorker:
    def __init__(self, avisos, comandos):
        self.avisos, self.comandos = avisos, comandos
        self.cancelar = threading.Event()
    def start(self):
        pass
    def is_alive(self):
        return True


class TestMigration(unittest.TestCase):
    def test_criteria_preserved(self):
        records = prepare_siger("NOMBRE FICTICIO PRUEBA\n | PRUEBA | ", "PERSONA", [])
        aplicar_edicion(records[0], "materno", "")
        records[1].estado = "SIN RESULTADOS"
        refreshed = prepare_siger("NOMBRE FICTICIO PRUEBA\n | PRUEBA | ", "PERSONA", records)
        self.assertEqual(refreshed[0].materno, "")
        self.assertEqual(len(pending_siger(refreshed)), 1)

    def test_nomina_normalization(self):
        records = prepare_nomina("NÓMBRE PRUEBA\nNOMBRE PRUEBA", [])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].consulta, "NOMBRE PRUEBA")

    def test_ui_and_event_contract(self):
        page = Mock()
        workspace, siger, nomina = build_workspace(page, FakeWorker)
        self.assertTrue(workspace.expand)
        self.assertTrue(siger.import_button.disabled)
        self.assertTrue(nomina.import_button.disabled)
        self.assertEqual(len(header("Prueba", lambda e: None)), 3)
        siger.input.value = "NOMBRE FICTICIO PRUEBA"
        siger.start_batch("consultar")
        action, pending = siger.comandos.get_nowait()
        self.assertEqual(action, "consultar")
        self.assertEqual(len(pending), 1)
        self.assertTrue(siger.input.disabled)
        self.assertFalse(nomina.input.disabled)
        siger.avisos.put(("trabajando", {"indice": 0}))
        siger.avisos.put(("fila", {"indice": 0, "estado": "ENCONTRADO", "cantidad": 2, "mensaje": "Prueba"}))
        siger.avisos.put(("fin", {}))
        siger.drain()
        self.assertEqual(siger.records[0].registros, 2)
        self.assertFalse(siger.running)
        self.assertEqual(siger.progress.value, 1)
        self.assertFalse(siger.export.disabled)
        self.assertEqual(len(nomina.records), 0)

    def test_pagination(self):
        _, siger, _ = build_workspace(Mock(), FakeWorker)
        siger.input.value = "\n".join(f"NOMBRE PRUEBA {i}" for i in range(PAGE_SIZE + 5))
        siger.prepare()
        siger.refresh(update=False)
        self.assertEqual(len(siger.body.controls), PAGE_SIZE)
        siger.offset = PAGE_SIZE
        siger.refresh(update=False)
        self.assertEqual(len(siger.body.controls), 5)


if __name__ == "__main__":
    unittest.main()

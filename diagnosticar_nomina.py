"""Diagnóstico local de Nómina, sin Flet y sin escribir ni subir resultados."""
from __future__ import annotations

import argparse
import queue
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import nomina

PRE_FLET = "39dcc128278a379a35cb4399d58a4602fa194e7d"


def motor_anterior():
    """Comparación explícita y opt-in con la revisión conocida, no con código de red."""
    root = Path(__file__).resolve().parent
    source = subprocess.check_output(["git", "show", f"{PRE_FLET}:nomina.py"], cwd=root)
    module = types.ModuleType("nomina_pre_flet")
    sys.modules[module.__name__] = module
    exec(compile(source, f"{PRE_FLET}:nomina.py", "exec"), module.__dict__)
    return module


def ejecutar(etiqueta, motor, nombre, visible):
    avisos = queue.Queue()
    cancelar = threading.Event()
    inicio = time.monotonic()
    hilo = threading.Thread(target=motor.ejecutar_lote,
                            args=([(0, nombre)], cancelar, avisos, visible), daemon=True)
    print(f"\n=== {etiqueta} ===", flush=True)
    hilo.start()
    resultado = "ERROR"
    try:
        while hilo.is_alive() or not avisos.empty():
            try:
                clase, dato = avisos.get(timeout=0.2)
            except queue.Empty:
                continue
            segundos = time.monotonic() - inicio
            if clase == "fase":
                print(f"{segundos:6.1f}s | {dato}", flush=True)
            elif clase == "trabajando":
                print(f"{segundos:6.1f}s | Preparando consulta", flush=True)
            elif clase == "fila":
                _, fila = dato
                resultado = fila.estado
                print(f"{segundos:6.1f}s | {fila.estado}", flush=True)
                if fila.estado == "ERROR":
                    print("Diagnóstico local:", fila.observacion, flush=True)
            elif clase == "error":
                print(f"{segundos:6.1f}s | {dato}", flush=True)
            elif clase == "fin":
                break
    except KeyboardInterrupt:
        cancelar.set()
        raise
    print(f"Resultado: {resultado}; total transcurrido: {time.monotonic() - inicio:.1f} s",
          flush=True)
    return resultado


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparar", action="store_true",
                        help="Ejecutar también el motor anterior a Flet desde el historial local de Git")
    parser.add_argument("--visible", action="store_true", help="Mostrar el navegador")
    args = parser.parse_args()
    nombre = input("Criterio autorizado (Enter = PERSONA FICTICIA PRUEBA): ").strip()
    nombre = nomina.normalizar(nombre or "PERSONA FICTICIA PRUEBA")
    if len(nombre.split()) < 2:
        parser.error("Se necesitan al menos dos palabras")
    if args.comparar:
        try:
            antiguo = motor_anterior()
        except (OSError, subprocess.CalledProcessError) as exc:
            parser.error(f"No se pudo recuperar la revisión anterior: {exc}")
        ejecutar("Motor original, antes de Flet", antiguo, nombre, args.visible)
    estado = ejecutar("Motor actual, sin Flet", nomina, nombre, args.visible)
    return 0 if estado in ("ENCONTRADO", "SIN RESULTADOS") else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Diagnóstico local de transporte RPC; observar el tráfico normal, sin reproducirlo."""
from __future__ import annotations

import argparse
import json
import time
import os
import tempfile
from pathlib import Path

from core import SIGER_URL, analizar_xml, preparar
from diagnosticar_rpc import capturar
from rpc_transporte import EMPRESAS, SOCIOS, origen_rpc, resumen_peticion, resumen_xml

PASOS = (
    ("buscar", "Realiza una búsqueda autorizada con varias coincidencias. Espera la tabla."),
    ("empresas_p2", "Pasa a página 2 de empresas y espera que se actualice."),
    ("seleccionar", "Regresa a página 1, selecciona una empresa con ficha pública. No pulses Revisar aún."),
    ("ficha", "Pulsa Revisar y espera la ficha pública."),
    ("socios_p1", "Abre Alta de socios y espera la primera página. No avances aún."),
    ("socios_p2", "Pulsa página 2 de socios y espera las filas nuevas."),
    ("cerrar", "Cierra el modal de socios y espera la ficha."),
    ("regresar", "Pulsa Regresar y espera la tabla de empresas."),
)


def estado_visible(contexto):
    tablas = []
    for frame in capturar(contexto):
        for tabla in frame.get("tables", []):
            id_ = (tabla.get("owner") or {}).get("id")
            if id_ not in (EMPRESAS, SOCIOS):
                continue
            paginas = [p.get("page") for p in tabla.get("paginators", []) if p.get("page")]
            tablas.append({"tabla": "socios" if id_ == SOCIOS else "empresas",
                           "filas_visibles": tabla.get("visible_rows"),
                           "paginador": paginas})
    return tablas


def guardar(destino, muestras):
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps({"version": 1, "muestras": muestras}, indent=2,
                                  ensure_ascii=False), encoding="utf-8")


def prueba_directa(contexto):
    """Probar el transporte original en una sesión aislada e independiente."""
    from app import JS_CONSULTA
    for pagina in contexto.pages:
        if pagina.is_closed():
            continue
        for frame in pagina.frames:
            if not origen_rpc(frame.url):
                continue
            if (frame.locator('input[type=password]:visible').count() or
                    not frame.locator('[id="formValores:consultaa"]').is_visible()):
                continue
            texto = input("Criterio autorizado para prueba directa (Enter = omitir): ").strip()
            if not texto:
                return {"paso": "directo", "omitido": True}
            try:
                criterio = preparar(texto, "PERSONA").criterios()
                inicio = time.monotonic()
                respuesta = frame.evaluate(JS_CONSULTA, criterio)
                info = {"paso": "directo", "http": respuesta["codigo"],
                        "ms": round((time.monotonic() - inicio) * 1000)}
                if respuesta["codigo"] == 200:
                    total, _ = analizar_xml(respuesta["cuerpo"])
                    info["total_busqueda"] = total
                    info.update(resumen_xml(respuesta["cuerpo"]))
                return info
            except Exception:
                # Nunca imprimir texto de excepciones, nombres, XML o ViewState.
                return {"paso": "directo", "error": "No se confirmó una respuesta válida."}
    return {"paso": "directo", "error": "No se encontró el formulario público activo."}


def main():
    parser = argparse.ArgumentParser(description="Diagnóstico local de transporte RPC")
    parser.add_argument("--directo", action="store_true",
                        help="Probar exclusivamente la petición AJAX original y contar sus filas")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    nombre = "rpc_transporte_directo.json" if args.directo else "rpc_transporte.json"
    destino = Path(os.getenv("LOCALAPPDATA", tempfile.gettempdir())) / "SIGERConsultas" / "Diagnostico" / nombre
    print("Prueba AJAX directa del motor original." if args.directo else
          "Diagnóstico pasivo de respuestas de SIGER. No reproduce solicitudes.")
    print("Inicia sesión manualmente y entra a Consulta pública, sin buscar todavía.")
    print("El informe contiene conteos y tiempos; no guarda datos de filas, nombres, tokens ni tráfico bruto.")
    muestras = []
    with sync_playwright() as pw:
        browser = None
        for canal in ("chrome", "msedge", None):
            try:
                browser = pw.chromium.launch(channel=canal, headless=False)
                break
            except Exception:
                continue
        if browser is None:
            print("No se pudo abrir un navegador. Ejecuta INSTALAR.bat.")
            return 1
        try:
            contexto = browser.new_context(locale="es-MX", viewport={"width": 1300, "height": 850})
            pagina = contexto.new_page()
            try:
                pagina.goto(SIGER_URL, wait_until="domcontentloaded", timeout=45000)
            except Exception:
                print("Abre el portal manualmente en la ventana separada.")
            if input("Cuando estés en Consulta pública, pulsa ENTER (Q = salir): ").strip().lower() == "q":
                return 0
            if args.directo:
                muestra = prueba_directa(contexto)
                guardar(destino, [muestra])
                print(json.dumps(muestra, ensure_ascii=False))
                print(f"Informe local: {destino}")
                return 0
            pendientes = []

            def observar(req):
                # No registrar login, cookies, cabeceras ni URLs. Solo observar
                # peticiones POST AJAX del origen oficial tras el acceso manual.
                try:
                    if req.method == "POST" and req.resource_type in ("xhr", "fetch") and origen_rpc(req.url):
                        pendientes.append(req)
                except Exception:
                    pass

            contexto.on("requestfinished", observar)
            try:
                for clave, instruccion in PASOS:
                    opcion = input(f"\n{clave}: {instruccion}\n[ENTER/S/Q] ").strip().lower()
                    if opcion == "q":
                        break
                    for pg in contexto.pages:
                        if not pg.is_closed():
                            try:
                                pg.wait_for_timeout(350)
                            except Exception:
                                pass
                    if opcion == "s":
                        muestras.append({"paso": clave, "omitido": True})
                        pendientes.clear()
                        continue
                    observadas = list(pendientes)
                    pendientes.clear()
                    resumen = [r for req in observadas if (r := resumen_peticion(req)) is not None]
                    muestra = {"paso": clave, "post_ajax_total": len(observadas),
                               "post_identificados": resumen, "tablas_visibles": estado_visible(contexto)}
                    muestras.append(muestra)
                    guardar(destino, muestras)
                    print(json.dumps(muestra, ensure_ascii=False))
            finally:
                contexto.remove_listener("requestfinished", observar)
                guardar(destino, muestras)
        finally:
            browser.close()
    print(f"\nInforme local: {destino}")
    print("Revisa el informe antes de compartirlo. No se transmitió nada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

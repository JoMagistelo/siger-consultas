"""Navegación RPC bajo demanda. Solo controles visibles y acceso ordinario del portal."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from core import analizar_xml
from rpc_transporte import solicitud, socios_completos_respuesta
from rpc_ajax import solicitar_pagina, estado_pagina, busqueda_nativa

TABLA = "formValores:dataTableCaratula"
SOCIOS = "formAltaSocio:tablaSocios"
FME = "revisarFmeForm:fmeFiltro"
REVISAR = "formValores:revisarFme"
PAGO = "formValores:revisarPago"
MODAL_PAGO = "formTipoPago:dialogPagoDerecho"
MODAL_SOCIOS = "dialogAltaSocio"
BOTON_SOCIOS = "revisarFmeForm:j_idt224"
CERRAR_SOCIOS = "formAltaSocio:j_idt140"
REGRESAR = "revisarFmeForm:j_idt261"
BUSCAR = "formValores:consultaa"
TIMEOUT = 120000
CAMPOS = {
    "FME": FME,
    "Razón social": "revisarFmeForm:j_idt163",
    "Objeto social": "revisarFmeForm:j_idt172",
    "Duración de la sociedad": "revisarFmeForm:j_idt181",
    "Domicilio social": "revisarFmeForm:j_idt190",
    "Nacionalidad": "revisarFmeForm:j_idt199",
    "Estatus FME": "revisarFmeForm:estatusFME",
    "RFC empresa": "revisarFmeForm:rfc",
    "Antecedente registral": "revisarFmeForm:j_idt167",
    "Régimen jurídico": "revisarFmeForm:j_idt176",
    "Giro": "revisarFmeForm:j_idt185",
    "Entidad federativa": "revisarFmeForm:j_idt194",
    "Municipio": "revisarFmeForm:j_idt203",
    "Oficina registral": "revisarFmeForm:j_idt211",
}
COLUMNAS_EMPRESAS = ("fme", "razon", "oficina")
COLUMNAS_SOCIOS = ("estatus", "nacionalidad", "nombre", "paterno", "materno",
                   "rfc", "serie", "fecha_constitucion", "acciones", "total", "valor")


class RpcError(Exception):
    pass


def normal(texto):
    return " ".join("".join(c for c in unicodedata.normalize("NFD", texto)
                           if unicodedata.category(c) != "Mn").upper().split())


def clave_empresa(empresa):
    return tuple(normal(str(empresa[k])) for k in COLUMNAS_EMPRESAS)


def validar_origen(frame):
    url = urlsplit(frame.url)
    if url.scheme != "https" or url.hostname != "rpc.economia.gob.mx" or url.port not in (None, 443):
        raise RpcError("La vista ya no pertenece al portal autorizado.")


def por_id(frame, identificador):
    return frame.locator(f'[id="{identificador}"]')


def visible(frame, identificador):
    return por_id(frame, identificador).is_visible()


def comprobar(cancelar):
    if cancelar.is_set():
        raise RpcError("Consulta de detalles cancelada.")


def esperar(page, comprobar_estado, cancelar, mensaje, timeout=TIMEOUT):
    limite = time.monotonic() + timeout / 1000
    while time.monotonic() < limite:
        comprobar(cancelar)
        resultado = comprobar_estado()
        if resultado is not None:
            return resultado
        page.wait_for_timeout(150)
    raise RpcError(mensaje)


def vista(page, ids, cancelar, timeout=TIMEOUT):
    def detectar():
        for frame in page.frames:
            if frame.name.startswith("__siger_consultas_worker_"):
                continue
            try:
                validar_origen(frame)
                if any(visible(frame, k) for k in ids):
                    return frame
            except Exception:
                continue
        return None
    return esperar(page, detectar, cancelar, "No apareció la vista esperada del RPC.", timeout)


def leer_paginador(texto):
    m = re.search(r"p[aá]gina\s+(\d+)\s+de\s+(\d+)\s*\((\d+)\s+registros?\)", texto, re.I)
    if not m:
        raise RpcError("No se pudo comprobar la paginación del RPC.")
    actual, paginas, total = map(int, m.groups())
    if not 1 <= actual <= paginas or total < 0:
        raise RpcError("Paginación inconsistente.")
    return actual, paginas, total


# El DOM se lee únicamente desde la tabla visible identificada; nunca desde HTML
# oculto, formularios de pago, respuestas privadas o valores de sesión.
JS_TABLA = r"""(el, socios) => {
  const visible = x => !!(x.getClientRects().length && getComputedStyle(x).visibility !== 'hidden');
  const tables = [...el.querySelectorAll('table')].filter(t =>
    visible(t) && t.closest('.ui-datatable') === el);
  const table = tables.find(t => t.tBodies.length && [...t.tBodies].some(b =>
    b.classList.contains('ui-datatable-data'))) ||
    tables.find(t => t.tBodies.length && [...t.tBodies].some(b => b.rows.length));
  if (!table) return null;
  const rows = [...table.tBodies].flatMap(b => [...b.rows])
    .filter(r => r.closest('table') === table && visible(r) &&
      !r.classList.contains('ui-datatable-empty-message'))
    .map(r => [...r.cells].map((c,i) => socios && (i === 6 || i === 9) ? '' : (c.innerText || '').trim()));
  const header = tables.flatMap(t => [...t.querySelectorAll('thead th')])
    .filter(visible).map(c => (c.innerText || '').trim());
  return {rows, header};
}"""


def leer_tabla(frame, tabla):
    validar_origen(frame)
    owner = por_id(frame, tabla)
    if not owner.is_visible():
        raise RpcError("La tabla solicitada no está visible.")
    data = owner.evaluate(JS_TABLA, tabla == SOCIOS)
    if data is None:
        raise RpcError("No se encontró el cuerpo de la tabla.")
    pagina = leer_paginador(por_id(frame, tabla + "_paginator_bottom").inner_text(timeout=5000))
    return pagina, data


def convertir_filas(data, tabla, total):
    headers = [normal(h).replace(" ", "") for h in data["header"]]
    # El diagnóstico muestra exactamente estos encabezados. La tabla de socios
    # contiene CURP y nacimiento, que no son necesarios y se excluyen del resultado.
    if tabla == TABLA:
        esperados = ("FME", "NOMBRE/RAZONSOCIAL", "OFICINAREGISTRAL")
        indices = (1, 2, 3)
        claves = COLUMNAS_EMPRESAS
    else:
        esperados = ("ESTATUS", "NACIONALIDAD", "NOMBRE", "APELLIDOPATERNO", "APELLIDOMATERNO",
                     "RFC", "CURP", "SERIE", "FECHADECONSTITUCION", "FECHADENACIMIENTO",
                     "ACCIONES", "TOTAL", "VALOR")
        indices = (0, 1, 2, 3, 4, 5, 7, 8, 10, 11, 12)
        claves = COLUMNAS_SOCIOS
    # Algunas tablas scrollables duplican el encabezado; buscar una secuencia
    # completa sin usar índices si el esquema observado deja de coincidir.
    if not any(tuple(headers[i:i+len(esperados)]) == esperados
               for i in range(len(headers)-len(esperados)+1)):
        raise RpcError("Los encabezados de la tabla cambiaron; no se interpretarán columnas incorrectas.")
    if total == 0:
        if any(len(r) > max(indices) for r in data["rows"]):
            raise RpcError("El portal indica cero pero devolvió filas.")
        return []
    filas = []
    for fila in data["rows"]:
        if len(fila) <= max(indices):
            raise RpcError("Fila incompleta en la tabla del RPC.")
        registro = dict(zip(claves, (fila[i] for i in indices)))
        if tabla == TABLA and (not registro["fme"] or not registro["razon"] or not registro["oficina"]):
            raise RpcError("Coincidencia registral sin identificación suficiente.")
        filas.append(registro)
    if not filas:
        raise RpcError("El portal informó registros pero la tabla está vacía.")
    return filas


def siguiente(frame, tabla, actual, paginas, total, cancelar, *, header=None):
    comprobar(cancelar)
    validar_origen(frame)
    # La petición usa el propio widget del portal, con su ViewState y tamaño
    # de página vigentes. Nunca se repite después de un despacho incierto.
    directo = solicitar_pagina(frame, tabla, actual, paginas, total)
    if directo is not None:
        def confirmada():
            estado = estado_pagina(frame, tabla)
            if estado is not None and leer_paginador(estado["paginador"]) == (actual+1, paginas, total):
                if estado["filas"] == directo["cantidad_esperada"]:
                    return estado
            return None
        confirmado = esperar(frame.page, confirmada, cancelar, "No se confirmó la página AJAX solicitada.", 15000)
        filas = directo["filas"]
        # Socios: analizar XML sin leer cada celda de la interfaz.
        # Empresas: conservar lectura DOM para vincular la evidencia original.
        if (tabla == SOCIOS and header is not None and filas is not None
                and len(filas) == directo["cantidad_esperada"] and all(len(f) == 13 for f in filas)):
            contenido = {"header": header, "rows": filas}
            try:
                convertidas = convertir_filas(contenido, tabla, total)
                primera = convertir_filas({"header": header, "rows": [confirmado["primera"]]}, tabla, total)
                if convertidas[:1] == primera:
                    contenido["transporte"] = "AJAX_XML"
                    return (actual+1, paginas, total), contenido
            except RpcError:
                pass
        # La página ya se solicitó: fallback de lectura, no nueva petición.
        estado, contenido = leer_tabla(frame, tabla)
        if estado != (actual+1, paginas, total) or len(contenido["rows"]) != directo["cantidad_esperada"]:
            raise RpcError("La página AJAX no coincide con los registros anunciados.")
        contenido["transporte"] = "AJAX_DOM"
        return estado, contenido
    paginador = por_id(frame, tabla + "_paginator_bottom")
    boton = paginador.locator(".ui-paginator-next:visible")
    if boton.count() != 1 or "ui-state-disabled" in (boton.get_attribute("class") or ""):
        # Variante del paginador PrimeFaces, con span en lugar de enlace.
        boton = paginador.get_by_text(str(actual+1), exact=True)
    if boton.count() != 1 or not boton.is_visible():
        raise RpcError("No se encontró un control único para avanzar de página.")
    boton.click(timeout=10000)
    def nueva_pagina():
        try:
            estado, data = leer_tabla(frame, tabla)
            if estado == (actual+1, paginas, total):
                return estado, data
        except Exception:
            pass
        return None
    return esperar(frame.page, nueva_pagina, cancelar, "El paginador no avanzó o cambió el total.")


def carpeta_evidencias():
    base = Path(os.getenv("LOCALAPPDATA", tempfile.gettempdir())) / "SIGERConsultas" / "EvidenciasRPC"
    destino = base / uuid4().hex
    destino.mkdir(parents=True, exist_ok=False)
    return destino


def capturar_evidencia(frame, tabla, archivo):
    """PNG de toda la página del portal, no sólo de la tabla de resultados."""
    validar_origen(frame)
    validar_origen(frame.page)
    elemento = por_id(frame, tabla)
    elemento.scroll_into_view_if_needed(timeout=10000)
    # Capturar también encabezado, criterios, paginación y el contenido fuera del
    # viewport. No capturar el escritorio (puede contener información ajena).
    frame.page.screenshot(path=str(archivo), full_page=True, timeout=15000,
                          animations="disabled", scale="device")


def recorrer(frame, tabla, cancelar, fase, destino=None, avance=None, *, inicial=None, metricas=None):
    (actual, paginas, total), data = inicial if inicial is not None else leer_tabla(frame, tabla)
    if actual != 1:
        raise RpcError("La extracción debe comenzar en la primera página.")
    filas, evidencias = [], []
    paginas_vistas = set()
    for numero in range(1, paginas+1):
        comprobar(cancelar)
        if tabla == TABLA or numero == 1 or numero == paginas or numero % 5 == 0:
            fase(f"Recuperando {'empresas' if tabla == TABLA else 'socios'}: página {numero}/{paginas}")
        if metricas is not None:
            modo = data.get("transporte", "DOM")
            metricas[modo] = metricas.get(modo, 0) + 1
        actuales = convertir_filas(data, tabla, total)
        firma = tuple(tuple(r.values()) for r in actuales)
        if firma and firma in paginas_vistas:
            raise RpcError("El portal repitió una página de resultados; no se confirmará una extracción completa.")
        paginas_vistas.add(firma)
        if tabla == TABLA:
            actuales = [dict(r, pagina=numero) for r in actuales]
        if destino is not None and total:
            archivo = destino / f"resultados_{numero:04d}.png"
            capturar_evidencia(frame, tabla, archivo)
            evidencias.append(str(archivo))
        filas.extend(actuales)
        if avance is not None:
            avance(list(filas), total)
        if numero < paginas:
            _, data = siguiente(frame, tabla, numero, paginas, total, cancelar, header=data["header"])
    if len(filas) != total:
        raise RpcError(f"Extracción incompleta: {len(filas)} de {total} filas.")
    return filas, evidencias


def respuesta_busqueda(response):
    try:
        p = urlsplit(response.url)
        return (p.scheme == "https" and p.hostname == "rpc.economia.gob.mx"
                and p.path.endswith("/consultaPublica/consultaPublica.xhtml")
                and response.request.method == "POST"
                and parse_qs(response.request.post_data or "").get("javax.faces.source") == [BUSCAR])
    except Exception:
        return False


def buscar(frame, criterios, cancelar, fase):
    comprobar(cancelar)
    validar_origen(frame)
    if not any(str(v).strip() for v in criterios.values()):
        raise RpcError("No se permiten búsquedas sin criterio.")
    if visible(frame, MODAL_PAGO):
        raise RpcError("Cierra manualmente el aviso de pago antes de continuar.")
    fase("Consultando criterio en el formulario público…")
    for campo, valor in (("fme", ""), ("clvOficina", ""), ("clvEstado", ""),
                         ("rsocial", criterios["razon"]), ("nombre", criterios["nombre"]),
                         ("apellido_paterno", criterios["paterno"]), ("apellido_materno", criterios["materno"])):
        control = por_id(frame, "formValores:" + campo)
        if control.is_visible() and control.is_editable():
            if control.input_value(timeout=5000) != valor:
                control.fill(valor, timeout=8000)
        elif valor:
            raise RpcError("No está disponible uno de los criterios del formulario.")
        elif control.count() and control.input_value(timeout=5000).strip():
            raise RpcError("Hay un criterio previo que no se puede limpiar.")
    # Marcar la tabla anterior para impedir aceptar resultados obsoletos,
    # incluso cuando dos búsquedas consecutivas tengan el mismo total.
    frame.evaluate(r"""id => {
      const el = document.getElementById(id);
      window.__rpcTablaAnterior = {el, changed:false};
      if (window.__rpcObservador) window.__rpcObservador.disconnect();
      if (el) {
        window.__rpcObservador = new MutationObserver(() => { window.__rpcTablaAnterior.changed = true; });
        window.__rpcObservador.observe(el, {childList:true, subtree:true, characterData:true});
      }
    }""", TABLA)
    # Usar el clic nativo para que PrimeFaces aplique su propia respuesta y ViewState.
    fase("Esperando respuesta de la búsqueda de SIGER…")
    nativa = busqueda_nativa(frame)
    with frame.page.expect_response(lambda r: respuesta_busqueda(r) and r.request.frame == frame, timeout=TIMEOUT) as evento:
        if nativa:
            if not busqueda_nativa(frame, ejecutar=True):
                raise RpcError("La vista cambió antes de despachar la búsqueda AJAX.")
        else:
            por_id(frame, BUSCAR).click(timeout=10000)
    respuesta = evento.value
    if respuesta.status != 200:
        raise RpcError(f"El RPC respondió HTTP {respuesta.status}.")
    cantidad, _ = analizar_xml(respuesta.text())
    fase(f"SIGER respondió: {cantidad} coincidencias. Verificando tabla…")
    def preparada():
        try:
            estado, data = leer_tabla(frame, TABLA)
            if estado[0] == 1 and estado[2] == cantidad:
                convertir_filas(data, TABLA, cantidad)
                # Esperar a que PrimeFaces termine de aplicar la actualización.
                if frame.evaluate(r"""id => {
                  const mark = window.__rpcTablaAnterior;
                  const changed = !mark || mark.changed || mark.el !== document.getElementById(id);
                  const idle = !window.PrimeFaces?.ajax?.Queue?.isEmpty || PrimeFaces.ajax.Queue.isEmpty();
                  return changed && idle;
                }""", TABLA):
                    return estado, data
        except Exception:
            pass
        return None
    try:
        esperar(frame.page, preparada, cancelar, "El servidor respondió pero no se confirmó la actualización visible de resultados.", 15000)
    finally:
        try:
            frame.evaluate("() => { window.__rpcObservador?.disconnect(); delete window.__rpcObservador; delete window.__rpcTablaAnterior; }")
        except Exception:
            pass
    return cantidad


def listar(frame, criterios, cancelar, fase, *, cantidad=None):
    if cantidad is None:
        cantidad = buscar(frame, criterios, cancelar, fase)
    if not cantidad:
        return {"empresas": [], "evidencias": [], "total": 0}
    destino = carpeta_evidencias()
    try:
        empresas, evidencias = recorrer(frame, TABLA, cancelar, fase, destino)
        if len(empresas) != cantidad:
            raise RpcError("El total cambió después de la búsqueda; vuelve a consultar.")
        return {"empresas": empresas, "evidencias": evidencias, "total": cantidad}
    except Exception:
        shutil.rmtree(destino, ignore_errors=True)
        raise


def leer_ficha(frame):
    validar_origen(frame)
    datos = frame.evaluate(r"""campos => {
      const datos = {};
      for (const [nombre, id] of Object.entries(campos)) {
        const el = document.getElementById(id);
        if (el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden' &&
            /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) datos[nombre] = String(el.value || '').trim();
      }
      return datos;
    }""", CAMPOS)
    # La fecha puede ser un texto y no un input: leer únicamente la celda contigua.
    fecha = frame.evaluate(r"""() => {
      const form = document.getElementById('revisarFmeForm');
      if (!form) return '';
      const td = [...form.querySelectorAll('td')].find(x =>
        x.children.length <= 2 && /^Fecha de inscripci[oó]n:?\s*$/i.test(x.innerText.trim()));
      return td?.nextElementSibling?.innerText?.trim() || '';
    }""")
    datos["Fecha de inscripción"] = fecha
    for i, tipo in ((0, "Física"), (1, "Moral")):
        radio = por_id(frame, f"revisarFmeForm:tipoPersona:{i}")
        if radio.count() == 1 and radio.is_checked():
            datos["Tipo de persona"] = tipo
    if not datos.get("FME") or not datos.get("Razón social"):
        raise RpcError("La ficha no contiene los campos de identificación esperados.")
    return datos


def seleccionar(frame, empresa, cancelar):
    pagina, data = leer_tabla(frame, TABLA)
    objetivo = int(empresa["pagina"])
    if objetivo < 1 or objetivo > pagina[1]:
        raise RpcError("La empresa ya no está en la página registrada; actualiza coincidencias.")
    while pagina[0] != objetivo:
        comprobar(cancelar)
        actual, paginas, total = pagina
        paginador = por_id(frame, TABLA + "_paginator_bottom")
        # Intentar primero el número de página exacto; si no está en la ventana
        # del paginador, avanzar/retroceder por el control nativo.
        boton = paginador.get_by_text(str(objetivo), exact=True)
        destino = objetivo
        if boton.count() != 1 or not boton.is_visible():
            direccion = 1 if objetivo > actual else -1
            boton = paginador.locator(".ui-paginator-next:visible" if direccion > 0 else ".ui-paginator-prev:visible")
            destino = actual + direccion
        if boton.count() != 1 or not boton.is_visible():
            raise RpcError("No se encontró el control de la página de la empresa.")
        boton.click(timeout=10000)
        def nueva_pagina():
            try:
                estado, contenido = leer_tabla(frame, TABLA)
                if estado == (destino, paginas, total):
                    return estado, contenido
            except Exception:
                pass
            return None
        pagina, data = esperar(frame.page, nueva_pagina, cancelar, "No se confirmó la página solicitada.")
    filas = convertir_filas(data, TABLA, pagina[2])
    matches = [i for i, r in enumerate(filas) if clave_empresa(r) == clave_empresa(empresa)]
    if len(matches) != 1:
        raise RpcError("No se pudo identificar inequívocamente la empresa; actualiza coincidencias.")
    owner = por_id(frame, TABLA)
    rows = owner.locator("tbody.ui-datatable-data > tr:visible")
    if rows.count() != len(filas):
        raise RpcError("La estructura de selección de filas cambió.")
    fila = rows.nth(matches[0])
    radio = fila.locator('input[type="radio"]')
    if radio.count() != 1:
        raise RpcError("No se encontró un selector único de la empresa.")
    box = fila.locator(".ui-radiobutton-box:visible")
    # Incluso la selección inicial debe recibir el clic normal del usuario.
    (box if box.count() == 1 else radio).click(timeout=10000)
    frame.page.wait_for_timeout(250)
    def seleccionada():
        try:
            if radio.is_checked() and frame.evaluate(
                "() => !window.PrimeFaces?.ajax?.Queue?.isEmpty || PrimeFaces.ajax.Queue.isEmpty()"
            ):
                if visible(frame, REVISAR) != visible(frame, PAGO):
                    return True
        except Exception:
            pass
        return None
    esperar(frame.page, seleccionada, cancelar, "No se confirmó la selección de la empresa.", 20000)


def revisar(frame, criterios, empresa, cancelar, fase, *, reutilizar=False, avance=None):
    page = frame.page
    if not reutilizar:
        buscar(frame, criterios, cancelar, fase)
    seleccionar(frame, empresa, cancelar)
    if visible(frame, PAGO):
        return {"estado": "RESTRINGIDA", "datos": {}, "socios": [],
                "mensaje": "Información no disponible para consulta pública sin pago."}
    if not visible(frame, REVISAR):
        raise RpcError("No se detectó el botón de revisión pública.")
    resultado = None
    try:
        comprobar(cancelar)
        fase("Abriendo la ficha registral pública…")
        por_id(frame, REVISAR).click(timeout=10000)
        ficha = vista(page, (FME, MODAL_PAGO), cancelar)
        if visible(ficha, MODAL_PAGO):
            resultado = {"estado": "RESTRINGIDA", "datos": {}, "socios": [],
                         "mensaje": "El portal requiere pago para revisar la ficha."}
            return resultado
        datos = leer_ficha(ficha)
        if normal(datos["FME"]) != normal(empresa["fme"]) or normal(datos["Razón social"]) != normal(empresa["razon"]):
            raise RpcError("La ficha no corresponde a la empresa seleccionada.")
        if datos.get("Oficina registral") and normal(datos["Oficina registral"]) != normal(empresa["oficina"]):
            raise RpcError("La oficina registral de la ficha no coincide.")
        resultado = {"estado": "PUBLICA", "datos": datos, "socios": [],
                     "socios_estado": "NO DISPONIBLE", "mensaje": ""}
        if not visible(ficha, BOTON_SOCIOS):
            resultado["mensaje"] = "La ficha no ofrece un control visible para consultar socios."
            return resultado
        resultado["socios_estado"] = "CARGANDO"
        if avance is not None:
            avance(dict(resultado))
        fase("Abriendo la tabla pública de socios…")
        respuestas = []
        def observar(request):
            meta = solicitud(request)
            if meta and meta["operacion"] == "abrir_socios":
                respuestas.append(request)
        page.on("requestfinished", observar)
        try:
            por_id(ficha, BOTON_SOCIOS).click(timeout=10000)
            modal = vista(page, (MODAL_SOCIOS, MODAL_PAGO), cancelar, 30000)
            if visible(modal, MODAL_PAGO):
                resultado["mensaje"] = "La consulta de socios requiere pago."
                resultado["socios_estado"] = "RESTRINGIDA"
                return resultado
            ultimo_avance = 0.0
            inicio_socios = time.monotonic()
            def socios_parciales(filas, total):
                nonlocal ultimo_avance
                resultado["socios"] = filas
                resultado["socios_total"] = total
                ahora = time.monotonic()
                if avance is not None and (ultimo_avance == 0 or ahora - ultimo_avance >= 0.5 or len(filas) == total):
                    avance(dict(resultado))
                    ultimo_avance = ahora
            inicial = leer_tabla(modal, SOCIOS)
            estado, data = inicial
            primeras = convertir_filas(data, SOCIOS, estado[2])
            comprobar(cancelar)
            socios = None
            if estado[0] == 1:
                socios = socios_completos_respuesta(respuestas, ficha, estado[2], primeras,
                                                    convertir_filas, data["header"])
            if socios is not None:
                fase(f"SIGER entregó {len(socios)} socios en su respuesta inicial; no se recorren páginas.")
                resultado["origen_socios"] = "RESPUESTA_XML"
                socios_parciales(socios, estado[2])
            else:
                resultado["origen_socios"] = "PAGINACION_AJAX_O_PORTAL"
                metricas = {}
                socios, _ = recorrer(modal, SOCIOS, cancelar, fase, avance=socios_parciales,
                                      inicial=inicial, metricas=metricas)
                resultado["metricas_socios"] = dict(metricas, segundos=round(time.monotonic()-inicio_socios, 2))
                fase(f"Socios: {len(socios)} · XML: {metricas.get('AJAX_XML', 0)} páginas · "
                     f"AJAX/DOM: {metricas.get('AJAX_DOM', 0)} · DOM: {metricas.get('DOM', 0)} · "
                     f"{resultado['metricas_socios']['segundos']} s")
            resultado["socios"] = socios
            resultado["socios_estado"] = "COMPLETA"
        except Exception as exc:
            resultado["socios_estado"] = "INCOMPLETA"
            resultado["mensaje"] = str(exc) if isinstance(exc, RpcError) else "No se completó la lectura de la tabla de socios."
        finally:
            try:
                page.remove_listener("requestfinished", observar)
            except Exception:
                pass
        return resultado
    finally:
        # Nunca aceptar, continuar ni interactuar con un procedimiento de pago.
        # Solo cerrar el diálogo conocido y regresar mediante el control observado.
        try:
            for f in page.frames:
                if f.name.startswith("__siger_consultas_worker_"):
                    continue
                try:
                    validar_origen(f)
                except Exception:
                    continue
                if visible(f, MODAL_PAGO):
                    cerrar = por_id(f, MODAL_PAGO).locator(".ui-dialog-titlebar-close:visible")
                    if cerrar.count() == 1:
                        cerrar.click(timeout=5000)
                if visible(f, MODAL_SOCIOS) and visible(f, CERRAR_SOCIOS):
                    por_id(f, CERRAR_SOCIOS).click(timeout=5000)
                    por_id(f, MODAL_SOCIOS).wait_for(state="hidden", timeout=10000)
                if visible(f, FME) and visible(f, REGRESAR):
                    por_id(f, REGRESAR).click(timeout=10000)
                    regreso = vista(page, (BUSCAR,), threading.Event(), 30000)
                    if resultado is not None:
                        resultado["retorno_confirmado"] = visible(regreso, TABLA)
                    break
        except Exception:
            if resultado is not None:
                resultado["aviso_regreso"] = "No se confirmó el regreso al buscador. Regresa manualmente en Chrome."


def vista_coincide(frame, criterios, lista, *, permitir_formulario_limpio=False):
    """Reutilizar solo una vista viva que conserva el criterio y las filas guardadas."""
    try:
        validar_origen(frame)
        if visible(frame, MODAL_PAGO) or not visible(frame, TABLA):
            return False
        valores = []
        for campo, valor in (("rsocial", criterios["razon"]), ("nombre", criterios["nombre"]),
                             ("apellido_paterno", criterios["paterno"]), ("apellido_materno", criterios["materno"])):
            control = por_id(frame, "formValores:" + campo)
            cantidad = control.count()
            if cantidad == 0 and not valor.strip():
                continue
            if cantidad != 1:
                return False
            valores.append((normal(control.input_value(timeout=2000)), normal(valor)))
        # Solo tras nuestro propio regreso confirmado: algunos formularios
        # limpian los criterios, pero conservan la tabla del mismo resultado.
        if any(a != b for a, b in valores) and not (
                permitir_formulario_limpio and valores and all(not a for a, _ in valores)):
            return False
        estado, data = leer_tabla(frame, TABLA)
        actual, _, total = estado
        if total != lista["total"]:
            return False
        esperadas = [clave_empresa(r) for r in lista["empresas"] if r["pagina"] == actual]
        presentes = [clave_empresa(r) for r in convertir_filas(data, TABLA, total)]
        return presentes == esperadas
    except Exception:
        return False


def listado_automatico(total):
    """Diez o más coincidencias: no paginar ni capturar fichas sin acción explícita."""
    return 0 <= total < 10


def listar_si_permitido(frame, criterios, cancelar, fase, cantidad):
    """Conservar el conteo sin recorrer ni capturar páginas grandes."""
    if not listado_automatico(cantidad):
        return None
    return listar(frame, criterios, cancelar, fase, cantidad=cantidad)


def extraccion_automatica(total, limite=9):
    """0: solo listado, umbral de seguridad obligatorio menor a 10."""
    if limite is not None and (type(limite) is not int or not 0 <= limite <= 30):
        raise ValueError("Umbral de extracción inválido.")
    return 0 < total < 10 and (limite is None or total <= limite)


def precargar_fichas(localizar, criterios, lista, cancelar, fase, publicar, *, pendientes=None):
    """Trabajo secuencial en el hilo del navegador; publicar cada ficha por separado.

    No repetir el listado completo. Si el portal conserva la tabla, se reutiliza.
    Los resultados parciales se entregan incluso si se interrumpe el recorrido.
    """
    empresas = [e for e in lista["empresas"] if pendientes is None or clave_empresa(e) in pendientes]
    retorno = False
    for i, empresa in enumerate(empresas, 1):
        if cancelar.is_set():
            break
        try:
            frame = localizar()
        except Exception:
            frame = None
        if frame is None:
            fase("Sesión RPC no disponible; las fichas restantes quedan pendientes.")
            break
        fase(f"Revisando ficha {i}/{len(empresas)}…")
        parcial = None
        reutilizar = False

        def avance(datos):
            nonlocal parcial
            parcial = datos
            publicar(empresa, datos)

        try:
            reutilizar = vista_coincide(frame, criterios, lista, permitir_formulario_limpio=True) if retorno else vista_coincide(frame, criterios, lista)
            retorno = False
            if not reutilizar:
                fase(f"Restaurando resultados para ficha {i}/{len(empresas)}…")
            ficha = revisar(frame, criterios, empresa, cancelar, fase,
                            reutilizar=reutilizar, avance=avance)
        except Exception as exc:
            ficha = dict(parcial) if parcial else {"estado": "ERROR", "datos": {}, "socios": []}
            ficha["socios_estado"] = "INCOMPLETA" if parcial else "ERROR"
            ficha["mensaje"] = str(exc)[:220] if isinstance(exc, RpcError) else "No se completó la ficha."
        publicar(empresa, ficha)
        retorno = ficha.get("retorno_confirmado", False) or (reutilizar and ficha.get("estado") == "RESTRINGIDA")
        if ficha.get("aviso_regreso"):
            fase("No se confirmó el regreso al buscador; las fichas restantes quedan pendientes.")
            break
        if cancelar.is_set():
            break


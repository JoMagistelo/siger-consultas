"""Diagnóstico interactivo de estructura RPC, sin extraer registros ni credenciales."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from core import SIGER_URL

HOST = "rpc.economia.gob.mx"
PASOS = (
    ("01_formulario", "Entra a Consulta pública, antes de buscar."),
    ("02_resultados_p1", "Realiza una búsqueda autorizada con varias coincidencias; deja visible la página 1."),
    ("03_resultados_p2", "Avanza a la página 2 de los resultados."),
    ("04_resultados_p1_regreso", "Vuelve a la página 1 y selecciona una empresa con ficha pública."),
    ("05_ficha", "Pulsa Revisar y deja visible la ficha de la empresa."),
    ("06_socios_p1", "Abre Alta de socios, usando el botón junto a Nombre de socios."),
    ("07_socios_p2", "Avanza a la página 2 de socios, si existe."),
    ("08_socios_cerrados", "Pulsa Cerrar en el modal de socios."),
    ("09_regreso", "Pulsa Regresar y deja visible la tabla de coincidencias."),
    ("10_restringido", "Si conoces una ficha restringida, pulsa Revisar hasta que aparezca el aviso. No pagues ni continúes."),
    ("11_sin_resultados", "Opcional: realiza una búsqueda de prueba que devuelva cero coincidencias."),
)

# Se ejecuta en el navegador. No devuelve HTML, textos libres, datos de las filas,
# valores de inputs, atributos href/onclick, cookies, ViewState ni contenido de red.
JS_ESTRUCTURA = r"""
() => {
  const norm = s => (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ').trim().replace(/:$/, '').toLowerCase();
  const labels = [
    'FME','Nombre/Razón Social','Nombre / Razón social','Razón social','Oficina registral',
    'Nombre(s)','Nombre','Apellido paterno','Apellido materno','RFC','CURP',
    'Objeto social','Duración de la sociedad','Domicilio social','Nacionalidad','Estatus FME',
    'Nombre de socios','Tipo de persona','Antecedente registral','Régimen jurídico',
    'Giro','Entidad Federativa','Municipio','Fecha de inscripción',
    'Forma precodificada','Acto','NCI','Fecha de ingreso','Número de documento','Modalidad','Ver PDF',
    'Estatus','Serie','Fecha de constitución','Fecha de nacimiento','Acciones','Total','Valor',
    'Consulta pública','Revisar FME','Alta de socios','Consultar','Buscar','Revisar',
    'Cerrar','Regresar','Continuar','Aceptar','Cancelar','Descargar','Siguiente','Anterior',
    'Persona física','Persona moral','Física','Moral','Socios','Nombre de socios',
    'No hay registros','Sin resultados','No se encontraron registros','No records found',
    'Información no disponible para consulta pública','Pago','Realizar pago','Pagar'
  ];
  const known = new Map(labels.map(s => [norm(s), s]));
  const label = s => known.get(norm(s)) || null;
  // Identificadores estructurales JSF: excluir tokens, valores dinámicos y segmentos largos.
  const ident = s => {
    if (!s || s.length > 160 || !/^[A-Za-z_][A-Za-z0-9_:-]*$/.test(s)) return null;
    if (/viewstate|csrf|token|password|passwd|secret|session|captcha|credential/i.test(s)) return null;
    if (/[A-Z]{3,4}\d{6}[A-Z0-9]{3,8}/i.test(s) || /\d{5,}/.test(s)) return null;
    if (s.split(':').some(p => p.length > 40)) return null;
    return s;
  };
  const safeClasses = new Set(['ui-datatable','ui-datatable-data','ui-datatable-tablewrapper',
    'ui-paginator','ui-paginator-next','ui-paginator-prev','ui-paginator-first','ui-paginator-last',
    'ui-paginator-page','ui-paginator-current','ui-state-active','ui-state-disabled','ui-dialog',
    'ui-dialog-title','ui-dialog-content','ui-dialog-titlebar-close','ui-radiobutton',
    'ui-radiobutton-box','ui-button','ui-inputfield','ui-inputtext','ui-outputlabel',
    'ui-panel','ui-panelgrid','ui-widget','ui-helper-hidden','ui-icon','ui-icon-person']);
  const classes = el => [...el.classList].filter(c => safeClasses.has(c));
  const visible = el => !!(el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden');
  const description = el => ({
    tag: el.tagName.toLowerCase(), id: ident(el.id), classes: classes(el), visible: visible(el)
  });
  const nodes = (root, sel, max=300) => Array.from(root.querySelectorAll(sel)).slice(0,max);
  const tables = nodes(document,'table',100).filter(visible).map(table => {
    const owner = table.closest('.ui-datatable') || table;
    const header = nodes(table,'thead th, thead td',60).map((el,i) => ({
      index:i, id:ident(el.id), label:label(el.textContent), colspan:el.colSpan
    }));
    const rows = Array.from(table.tBodies).flatMap(b => Array.from(b.rows))
      .filter(r => r.closest('table') === table && visible(r));
    const first = rows[0];
    const sample = first ? Array.from(first.cells).slice(0,60).map((cell,i) => ({
      index:i, colspan:cell.colSpan,
      controls:nodes(cell,'input:not([type=hidden]),button,a,[role=radio]',12)
        .map(el => ({...description(el), type: ['radio','checkbox','button','submit','text'].includes(el.type) ? el.type:null,
          label:label(el.textContent) || label(el.getAttribute('aria-label'))}))
    })) : [];
    const paginators = nodes(owner,'.ui-paginator',6).filter(visible).map(p => ({
      ...description(p),
      controls:nodes(p,'a,button,[role=button]',40).map(el => ({
        ...description(el), disabled:el.classList.contains('ui-state-disabled') || el.disabled === true,
        label:label(el.textContent) || label(el.getAttribute('aria-label'))
      })),
      // Only parse the known paginator format, never return the original string.
      page:(p.textContent.match(/p[aá]gina\s+(\d{1,5})\s+de\s+(\d{1,5})\s*\((\d{1,7})\s+registros?\)/i) || []).slice(1).map(Number)
    }));
    return {...description(table), owner:description(owner), header, visible_rows:rows.length,
      first_row_structure:sample, paginators};
  });
  const fields = nodes(document,'label, .ui-outputlabel, td, span',3500).filter(el => {
    if (!visible(el) || !label(el.textContent) || el.children.length > 2) return false;
    return el.tagName === 'LABEL' || el.tagName === 'TD' || el.classList.contains('ui-outputlabel');
  }).slice(0,180).map(el => {
    const forId = ident(el.getAttribute('for'));
    const target = forId ? document.getElementById(forId) : null;
    const nearby = target ? [target] : nodes(el.nextElementSibling || el.parentElement,
      'input:not([type=hidden]),textarea,select,button,a',8);
    return {...description(el), label:label(el.textContent), for_id:forId,
      controls:nearby.filter(x => x.type !== 'password' && x.type !== 'hidden').map(description)};
  });
  // Extraer únicamente referencias estructurales de llamadas PrimeFaces declaradas.
  // No guardar atributos JS, parámetros, cuerpos de solicitudes ni ViewState.
  const ajax = el => {
    const raw = el.getAttribute('onclick') || '';
    if (!/PrimeFaces\.(ab|ajax\.Request\.handle)\s*\(/.test(raw)) return null;
    const out = {};
    for (const [key, name] of [['s','source'],['p','process'],['u','update']]) {
      const re = new RegExp("(?:\\{|,)\\s*" + key + "\\s*:\\s*(['\"])(.*?)\\1");
      const match = raw.match(re);
      if (match) {
        const ids = match[2].split(/\s+/).filter(Boolean).map(x =>
          /^@(this|form|all|none)$/.test(x) ? x : ident(x)).filter(Boolean);
        if (ids.length) out[name] = ids;
      }
    }
    return Object.keys(out).length ? out : null;
  };
  const controls = nodes(document,'button,a,input[type=button],input[type=submit],[role=button]',450)
    .filter(visible).map(el => ({...description(el),
      label:label(el.textContent) || label(el.getAttribute('aria-label')) || label(el.getAttribute('title')),
      // Known input-button labels only; never read editable input values.
      button_label:el.tagName === 'INPUT' ? label(el.getAttribute('value')) : null,
      ajax_components:ajax(el),
      disabled:el.disabled === true || el.classList.contains('ui-state-disabled')
    })).filter(el => el.id || el.label || el.button_label || el.classes.length);
  const dialogs = nodes(document,'.ui-dialog,[role=dialog]',30).filter(visible).map(el => ({
    ...description(el), title:label(el.querySelector('.ui-dialog-title')?.textContent),
    // Recognize only explicit indicators, not message text.
    flags: {payment:/\b(pago|pagar|derechos|tarifa|costo)\b/i.test(el.textContent),
      restricted:/no disponible|restringid[ao]|no autorizad[ao]/i.test(el.textContent)}
  }));
  const messages = nodes(document,'.ui-messages,.ui-message,.ui-growl,.ui-datatable-empty-message,[role=alert]',30)
    .filter(visible).map(el => ({...description(el),
      flags:{payment:/\b(pago|pagar|derechos|tarifa|costo)\b/i.test(el.textContent),
        restricted:/no disponible|restringid[ao]|no autorizad[ao]/i.test(el.textContent),
        empty:/no hay registros|sin resultados|no se encontraron registros|no records found/i.test(el.textContent)}
    }));
  return {tables, fields, controls, dialogs, messages};
}
"""


def permitido(url):
    try:
        p = urlsplit(url)
        return p.scheme == "https" and p.hostname == HOST and p.port in (None, 443) and p.path.startswith("/siger2/")
    except ValueError:
        return False


def capturar(contexto):
    frames = []
    for pagina in contexto.pages:
        if pagina.is_closed():
            continue
        for frame in pagina.frames:
            if not permitido(frame.url):
                continue
            try:
                # Nunca inspeccionar pantallas de acceso ni campos de contraseña.
                if frame.locator("input[type=password]:visible").count():
                    continue
                estructura = frame.evaluate(JS_ESTRUCTURA)
                if any(estructura.get(k) for k in ("tables", "fields", "dialogs", "messages")):
                    frames.append(estructura)
            except Exception:
                # No serializar excepciones Playwright: pueden contener información sensible.
                continue
    return frames


def guardar(destino, muestras):
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps({"version": 1, "muestras": muestras}, ensure_ascii=False, indent=2),
                       encoding="utf-8")


def main():
    from playwright.sync_api import sync_playwright

    # Contexto efímero independiente; nunca adjuntarse al Chrome personal ni reutilizar perfiles.
    destino = Path(os.getenv("LOCALAPPDATA", tempfile.gettempdir())) / "SIGERConsultas" / "Diagnostico" / "rpc_estructura.json"
    print("Diagnóstico estructural RPC. No automatiza búsquedas, pagos ni CAPTCHA.")
    print("Inicia sesión manualmente en la ventana separada. No compartas credenciales.")
    print("ENTER = capturar pantalla actual; S = omitir; Q = terminar.")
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
            print("No se pudo abrir Chrome, Edge ni Chromium. Ejecuta INSTALAR.bat.")
            return 1
        try:
            contexto = browser.new_context(locale="es-MX", viewport={"width": 1300, "height": 850})
            pagina = contexto.new_page()
            try:
                pagina.goto(SIGER_URL, wait_until="domcontentloaded", timeout=45000)
            except Exception:
                print("Si no cargó, abre SIGER manualmente en esta misma ventana.")
            for clave, instruccion in PASOS:
                while True:
                    opcion = input(f"\n{clave}: {instruccion}\n[ENTER/S/Q] ").strip().lower()
                    if opcion == "q":
                        break
                    if opcion == "s":
                        muestras.append({"paso": clave, "omitido": True})
                        break
                    if opcion:
                        continue
                    frames = capturar(contexto)
                    if not frames:
                        print("No se detectó estructura RPC. Verifica la ventana y vuelve a intentar o pulsa S.")
                        continue
                    muestras.append({"paso": clave, "frames": frames})
                    guardar(destino, muestras)
                    print(f"Capturado: {len(frames)} frame(s).")
                    break
                if opcion == "q":
                    break
            guardar(destino, muestras)
        finally:
            browser.close()
    print(f"\nArchivo local: {destino}")
    print("Revísalo antes de compartir. No se subió ningún archivo.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

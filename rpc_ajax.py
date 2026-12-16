"""Transporte AJAX ordinario a través del cliente PrimeFaces de la vista pública.

No inventa endpoints, no altera límites de página y no reenvía una petición
después de haberla despachado. El cliente del portal conserva el ViewState.
"""
from __future__ import annotations

from rpc_transporte import EMPRESAS, SOCIOS, filas_xml, origen_rpc, solicitud, updates_xml

# El widget tiene que existir en la página visible y pertenecer a la tabla.
# setPage recibe un índice base cero y genera el AJAX ordinario del paginador.
JS_PAGINADOR = r"""({tabla, actual, destino, paginas, total, ejecutar}) => {
    const el = document.getElementById(tabla);
    const pag = document.getElementById(tabla + '_paginator_bottom');
    const visible = x => !!(x && x.getClientRects().length &&
        getComputedStyle(x).visibility !== 'hidden');
    if (!visible(el) || !visible(pag) ||
        visible(document.getElementById('formTipoPago:dialogPagoDerecho'))) return null;
    const pf = window.PrimeFaces;
    if (!pf?.widgets || !pf.ajax?.Queue?.isEmpty || !pf.ajax.Queue.isEmpty()) return null;
    const widgets = Object.values(pf.widgets).filter(w => w && w.id === tabla);
    if (widgets.length !== 1) return null;
    const w = widgets[0];
    const p = typeof w.getPaginator === 'function' ? w.getPaginator() : w.paginator;
    if (!p || typeof p.setPage !== 'function' || !p.cfg) return null;
    const pagina = Number(p.cfg.page);
    const rows = Number(p.cfg.rows);
    const count = Number(p.cfg.rowCount);
    if (!Number.isInteger(rows) || rows <= 0 || count !== total ||
        Math.ceil(count / rows) !== paginas || pagina !== actual - 1 ||
        destino !== actual + 1 || destino > paginas) return null;
    // Solo avanzar una página como lo haría el control público habilitado.
    const next = pag.querySelector('.ui-paginator-next');
    if (!visible(next) || next.classList.contains('ui-state-disabled') ||
        next.getAttribute('aria-disabled') === 'true') return null;
    if (ejecutar) p.setPage(destino - 1);
    return {first:(destino - 1)*rows, rows:rows};
}"""


def parametros_pagina(frame, tabla, actual, paginas, total, *, ejecutar=False):
    if tabla not in (EMPRESAS, SOCIOS) or not origen_rpc(frame.url):
        return None
    return frame.evaluate(JS_PAGINADOR, {
        "tabla": tabla, "actual": actual, "destino": actual+1,
        "paginas": paginas, "total": total, "ejecutar": ejecutar,
    })


def coincide_respuesta(response, frame, tabla, params):
    try:
        req = response.request
        info = solicitud(req)
        prefijo = "socios" if tabla == SOCIOS else "empresas"
        return (req.frame == frame and origen_rpc(response.url)
                and info is not None and info["operacion"] == prefijo
                and info.get(prefijo+"_first") == params["first"]
                and info.get(prefijo+"_rows") == params["rows"])
    except Exception:
        return False


def solicitar_pagina(frame, tabla, actual, paginas, total):
    """None solo significa que no se envió nada; después de enviar, no hay retry."""
    params = parametros_pagina(frame, tabla, actual, paginas, total)
    if params is None:
        return None
    with frame.page.expect_response(
            lambda r: coincide_respuesta(r, frame, tabla, params), timeout=20000) as evento:
        emitidos = parametros_pagina(frame, tabla, actual, paginas, total, ejecutar=True)
        if emitidos != params:
            raise RuntimeError("No se confirmó el despacho de paginación.")
    respuesta = evento.value
    if respuesta.status != 200:
        raise RuntimeError("Respuesta de paginación no válida.")
    cuerpo = respuesta.text()
    updates_xml(cuerpo)  # No aceptar redirects, errores ni XML inválido como una página.
    try:
        filas = filas_xml(cuerpo, tabla)
    except ValueError:
        filas = None
    return {"filas": filas, "cantidad_esperada": min(params["rows"], total-params["first"])}


JS_ESTADO = r"""tabla => {
    const pag = document.getElementById(tabla + '_paginator_bottom');
    const el = document.getElementById(tabla);
    if (!pag || !el || !el.getClientRects().length ||
        !window.PrimeFaces?.ajax?.Queue?.isEmpty ||
        !PrimeFaces.ajax.Queue.isEmpty()) return null;
    const body = document.getElementById(tabla + '_data');
    if (!body) return null;
    const rows = [...body.rows].filter(r => r.getClientRects().length &&
        !r.classList.contains('ui-datatable-empty-message'));
    const primera = rows.length ? [...rows[0].cells].map((c,i) => tabla === 'formAltaSocio:tablaSocios' && (i === 6 || i === 9) ? '' : c.innerText.trim()) : [];
    return {paginador:pag.innerText, filas:rows.length, primera};
}"""


def estado_pagina(frame, tabla):
    if not origen_rpc(frame.url):
        return None
    return frame.evaluate(JS_ESTADO, tabla)


# Solo se usa la variante AJAX cuando el botón declara una llamada simple y
# compatible con el contrato original. Cualquier callback/configuración nueva
# conserva el flujo nativo del botón, sin inventar parámetros.
JS_BUSQUEDA = r"""ejecutar => {
    const id = 'formValores:consultaa';
    const el = document.getElementById(id);
    const form = document.getElementById('formValores');
    const pf = window.PrimeFaces;
    const vis = x => !!(x && x.getClientRects().length &&
        getComputedStyle(x).visibility !== 'hidden');
    if (!vis(el) || !form || el.disabled || el.classList.contains('ui-state-disabled') ||
        vis(document.getElementById('formTipoPago:dialogPagoDerecho')) ||
        !pf?.ab || !pf.ajax?.Queue?.isEmpty || !pf.ajax.Queue.isEmpty()) return false;
    const estado = form.querySelector('input[name="javax.faces.ViewState"]');
    if (!estado?.value) return false;
    const raw = el.getAttribute('onclick') || '';
    const match = raw.match(/^\s*(?:return\s+)?PrimeFaces\.ab\(\s*\{([^{}]*)\}\s*\)\s*;?\s*(?:return\s+false\s*;?)?\s*$/);
    if (!match) return false;
    const cfg = {};
    for (const parte of match[1].split(',')) {
        const m = parte.match(/^\s*([sfpu])\s*:\s*(['"])([^'"]*)\2\s*$/);
        if (!m || Object.hasOwn(cfg, m[1])) return false;
        cfg[m[1]] = m[3];
    }
    if (cfg.s !== id || (cfg.f && cfg.f !== 'formValores')) return false;
    const updates = (cfg.u || '').trim().split(/\s+/);
    if (!updates.includes('formValores:dataTableCaratula') ||
        !updates.includes('formValores:panelBotones')) return false;
    if (ejecutar) pf.ab(cfg);
    return true;
}"""


def busqueda_nativa(frame, *, ejecutar=False):
    if not origen_rpc(frame.url):
        return False
    return frame.evaluate(JS_BUSQUEDA, ejecutar) is True

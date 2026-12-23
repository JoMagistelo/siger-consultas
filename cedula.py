"""Lectura local de la evaluación y llenado de una copia de la cédula.

No se ejecuta VBA ni se guardan expedientes en una base de datos.
Los servicios externos se consultan por nombre a solicitud del operador.
"""
from __future__ import annotations

from copy import copy
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
import json
import posixpath
import re
import unicodedata
from urllib.parse import quote
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
import warnings
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.drawing.image import Image as ExcelImage
from openpyxl.drawing.spreadsheet_drawing import OneCellAnchor, AnchorMarker
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.utils.cell import range_boundaries, get_column_letter
from openpyxl.cell.cell import MergedCell
from PIL import Image, ImageOps
from nomina import normalizar as normalizar_nomina, URL as NOMINA_URL

DIRECTORIO = ("https://directorio.buengobierno.gob.mx/"
              "Apidirectorio-1.0-SNAPSHOT/webresources/directorio")
FOTOS = "https://fotos.buengobierno.gob.mx/f16om03/"
FUENTE = "Evaluación socioeconómica"
PERSONALES = ("Nombre(s)", "Apellido Paterno", "Apellido Materno", "CURP",
              "CURP Corrección", "RFC", "Estado civil", "Institución", "Área",
              "Puesto", "Día de evaluación 1", "Día de evaluación 2", "Motivo",
              "correo personal", "Celular personal", "teléfono de casa")
TABLAS = {
    "Vínculos": ("Vinculos", ("Año", "Tipo", "Tipo Relación", "Especifique",
        "Institución conexión", "Puesto conexión", "Institución actual",
        "Puesto actual", "Nombre", "Fuente(s)", "Observaciones")),
    "Cuentas Bancarias": ("Tabla7", ("Tipo", "Institución", "Ultimos 4 digitos",
        "Fecha de Corte", "Monto Inicial", "Saldo al Corte", "Cargos", "abonos", "Observacion")),
    "Bienes inmuebles": ("Tabla2", ("Tipo", "Situación", "%", "M2", "Forma adquisición",
        "Transmisor", "Valor/Renta", "Forma de pago", "Ubicación", "Periodo de tiempo",
        "Fuente(s)", "Observación")),
    "Vehículos": ("Tabla8", ("Tipo", "Marca", "Modelo", "Año", "Forma Adquisición",
        "Transmisor", "Valor", "Forma de pago", "Fecha Adquisición", "Fuente(s)", "Observación")),
}
# Importes monetarios (no identificadores, años, superficies ni porcentajes).
FORMATO_CONTABLE = r'_("$"* #,##0.00_);_("$"* \(#,##0.00\);_("$"* 0.00_);_(@_)'
CAMPOS_MONETARIOS = frozenset(("monto inicial", "saldo al corte", "cargos", "abonos",
    "valor/renta", "valor", "valor de la operacion", "saldo final", "monto del enganche",
    "monto del adeudo", "monto de la modificacion", "monto mensual", "saldo", "renta"))


@dataclass
class Evaluacion:
    personales: dict = field(default_factory=dict)
    secciones: dict = field(default_factory=dict)
    avisos: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CargoVinculo:
    nombre: str
    institucion: str
    puesto: str
    fecha: str


def normalizar(texto):
    texto = unicodedata.normalize("NFC", str(texto or "")).casefold()
    texto = " ".join(texto.split())
    return texto.translate(str.maketrans("áàäâéèëêíìïîóòöôúùüû", "aaaaeeeeiiiioooouuuu"))


def presente(valor):
    return valor is not None and (not isinstance(valor, str) or bool(valor.strip()))


def texto(valor):
    if not presente(valor):
        return ""
    if isinstance(valor, (date, datetime)):
        return valor.strftime("%d/%m/%Y")
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor).strip()


def es_monetario(campo):
    return normalizar(campo) in CAMPOS_MONETARIOS


def texto_campo(campo, valor):
    """Mismo formato de presentación para las tablas y las observaciones."""
    if campo == "Dependiente económico":
        if valor is True:
            return "☑ Sí"
        if valor is False:
            return "☐ No"
        if not presente(valor):
            return "— No declarado"
    if es_monetario(campo) and type(valor) in (int, float):
        return f"${valor:,.2f}" if valor >= 0 else f"(${abs(valor):,.2f})"
    if campo == "%" and type(valor) in (int, float):
        return f"{valor:.1%}"
    return texto(valor)


def metadatos_homologados(evaluacion):
    """Agrupa únicamente la presentación; mantiene intacta la extracción original."""
    secciones = evaluacion.secciones
    familiares = ("Hijos", "Padres", "Hermanos", "Dependientes económicos")
    financieros = ("Activos financieros", "Pasivos financieros")
    familia = []
    for grupo, relacion in (("Hijos", "Hijo(a)"), ("Padres", "Padre/madre"),
                            ("Hermanos", "Hermano(a)"), ("Dependientes económicos", "Dependiente económico")):
        for r in secciones.get(grupo, []):
            declarado = r.get("Dependiente")
            if grupo == "Dependientes económicos":
                dependencia = True
            elif declarado is True or normalizar(declarado) == "si":
                dependencia = True
            elif declarado is False or normalizar(declarado) == "no":
                dependencia = False
            else:
                dependencia = declarado  # No convertir un dato desconocido en "No".
            familia.append({"Nombre": r.get("Nombre"), "Relación": r.get("Relación") or relacion,
                "Edad": r.get("Edad"), "Dependiente económico": dependencia,
                "Ingresos propios": r.get("Ingresos propios"), "Ocupación": r.get("Ocupación"),
                "Habita en domicilio": r.get("Habita en domicilio"), "Origen": grupo,
                **{k: v for k, v in r.items() if k not in ("Nombre", "Relación", "Edad", "Dependiente",
                    "Dependiente económico", "Ingresos propios", "Ocupación", "Habita en domicilio", "Origen")}})
    cuentas = []
    for grupo, naturaleza in (("Activos financieros", "Activo"), ("Pasivos financieros", "Pasivo")):
        for r in secciones.get(grupo, []):
            cuentas.append({"Naturaleza": naturaleza, "Tipo": r.get("Tipo"),
                "Institución": r.get("Institución"), "Últimos 4 dígitos": r.get("Últimos 4 dígitos"),
                "Saldo final": r.get("Saldo final"),
                **{k: v for k, v in r.items() if k not in ("Naturaleza", "Tipo", "Institución",
                                                          "Últimos 4 dígitos", "Saldo final")}})
    resultado = {}
    for titulo, rows in secciones.items():
        if titulo in familiares:
            resultado.setdefault("Estructura familiar", familia)
        elif titulo in financieros:
            resultado.setdefault("Activos y pasivos financieros", cuentas)
        else:
            resultado[titulo] = rows
    return resultado


def observaciones(datos, excluir=()):
    return "; ".join(f"{k}: {texto_campo(k, v)}" for k, v in datos.items()
                     if k not in excluir and presente(v))


def _leer_libro(path, *, datos):
    # No aceptar otros formatos ni ejecutar macros; limitar descompresión.
    path = Path(path)
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        raise ValueError("Selecciona un archivo Excel .xlsx o .xlsm.")
    with ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024:
            raise ValueError("El Excel excede el límite de tamaño descomprimido.")
    with warnings.catch_warnings():
        # Los controles de Excel se leen directamente del OOXML, no se modifica el origen.
        warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
        return load_workbook(path, data_only=datos, keep_links=not datos)


def _rels(z, part):
    dirname, basename = posixpath.split(part)
    rel = posixpath.join(dirname, "_rels", basename + ".rels")
    if rel not in z.namelist():
        return {}
    return {e.get("Id"): (e.get("Target").lstrip("/") if e.get("Target").startswith("/")
            else posixpath.normpath(posixpath.join(dirname, e.get("Target"))))
            for e in ET.fromstring(z.read(rel)) if e.get("TargetMode") != "External"}


def _id(node):
    return next((v for k, v in node.attrib.items() if k.endswith("}id")), None)


def _controls(path):
    """Resuelve los ComboBox de formulario por hoja, celda enlazada y catálogo."""
    result = {}
    with ZipFile(path) as z:
        book = "xl/workbook.xml"
        rels = _rels(z, book)
        for sheet in ET.fromstring(z.read(book)).iter():
            if sheet.tag.split("}")[-1] != "sheet":
                continue
            part = rels.get(_id(sheet))
            if not part:
                continue
            links = _rels(z, part)
            for control in ET.fromstring(z.read(part)).iter():
                if control.tag.split("}")[-1] != "control":
                    continue
                target = links.get(_id(control), "")
                if "/ctrlProps/" not in target:
                    continue
                a = ET.fromstring(z.read(target)).attrib
                link, rango = a.get("fmlaLink"), a.get("fmlaRange")
                if not link or not rango:
                    continue
                cell = link.rsplit("!", 1)[-1].replace("$", "")
                result[(sheet.get("name"), cell)] = (rango, a.get("sel"))
    return result


def extraer(path):
    w = _leer_libro(path, datos=True)
    try:
        if not all(s in w.sheetnames for s in ("Entorno Social", "Datos Económicos", "Combos")):
            raise ValueError("No se reconoce el formato de evaluación socioeconómica.")
        s, e = w["Entorno Social"], w["Datos Económicos"]
        for sheet, cell, label in ((s, "B6", "datos de identificacion"), (s, "D299", "tipo de referencia"),
                                   (e, "B107", "inmuebles"), (e, "B301", "vehiculos"),
                                   (e, "AD461", "institucion"), (e, "AD557", "institucion")):
            if label not in normalizar(sheet[cell].value):
                raise ValueError("El diseño de la evaluación no coincide con la versión compatible.")
        controls = _controls(path)
        out = Evaluacion()
        def val(sh, addr):
            value = sh[addr].value
            ctl = controls.get((sh.title, addr))
            if not ctl:
                return value
            rango, seleccionado = ctl
            try:
                catalog, ref = rango.rsplit("!", 1)
                catalog = catalog.strip("'")
                a, b, c, d = range_boundaries(ref.replace("$", ""))
                options = [w[catalog].cell(r, col).value for r in range(b, d+1) for col in range(a, c+1)]
                index = int(value if presente(value) else seleccionado or 0)
                return options[index - 1] if 0 < index <= len(options) else None
            except (KeyError, ValueError, TypeError, IndexError):
                out.avisos.append(f"No se pudo leer un selector: {sh.title} {addr}.")
                return None

        def row(sh, fields, r=None):
            return {key: val(sh, addr if r is None else f"{addr}{r}") for key, addr in fields.items()}

        # Etiquetas y celdas ancla de las regiones combinadas de la versión CSE.
        out.personales = dict.fromkeys(PERSONALES)
        out.personales.update(row(s, {"Nombre(s)": "AK10", "Apellido Paterno": "G10",
            "Apellido Materno": "V10", "RFC": "G13", "CURP": "V13", "Estado civil": "BB13",
            "Institución": "K157", "Puesto": "F159"}))
        # Las fechas de elaboración, domicilio y empleo anterior no se convierten
        # en días de evaluación, contactos personales ni puesto actual sin evidencia.
        generales = dict(out.personales)
        generales.update(row(s, {"Fecha de elaboración": "AT4", "Tipo de inmueble donde reside": "J17",
            "Donde habita es": "Z17", "Tiempo de residencia": "AV17", "Unidad de tiempo": "BA17"}))
        out.secciones["Identificación"] = [generales]
        def append_rows(title, sh, fields, rows, anchors):
            result = []
            for r in rows:
                d = row(sh, fields, r)
                if any(presente(d.get(k)) for k in anchors):
                    if sh.row_dimensions[r].hidden:
                        if (title in ("Activos financieros", "Pasivos financieros")
                                and presente(d.get("Últimos 4 dígitos"))
                                and not any(presente(d.get(k)) for k in ("Tipo", "Institución", "Saldo final"))):
                            out.avisos.append(f"{title}: renglón oculto ({r}) con sólo terminación de cuenta; "
                                              "no contiene tipo, institución ni saldo. No se importó como cuenta.")
                        else:
                            out.avisos.append(f"{title}: renglón oculto con datos ({r}); no se importó.")
                    else:
                        result.append(d)
            out.secciones[title] = result
            return result
        append_rows("Hijos", s, {"Nombre": "E", "Edad": "AG", "Dependiente": "AN",
            "Ingresos propios": "AV"}, range(45, 64, 2), ("Nombre", "Edad"))
        append_rows("Padres", s, {"Relación": "B", "Nombre": "G", "Dependiente": "AS"},
                    (70, 72), ("Nombre",))
        append_rows("Hermanos", s, {"Nombre": "E", "Dependiente": "AN", "Ocupación": "AV"},
                    range(81, 100, 2), ("Nombre", "Ocupación"))
        append_rows("Dependientes económicos", s, {"Nombre": "E", "Relación": "AN", "Habita en domicilio": "AV"},
                    range(107, 126, 2), ("Nombre", "Relación"))
        refs = append_rows("Referencias", s, {"Tipo de referencia": "D", "Nombre": "L",
            "Relación": "AK", "Teléfono": "AR", "Extensión": "AZ"}, range(301, 312, 2), ("Nombre", "Teléfono"))
        for d in refs:
            d["Teléfono"] = texto(d["Teléfono"])
            d["Extensión"] = texto(d["Extensión"])
        juridica = []
        for title, start, count in (("Proceso administrativo", 327, "BB324"), ("Juicio", 395, "BB392")):
            n = val(s, count)
            for r in range(start, start + 13*5, 13):
                d = {"Tipo": title, "Fecha de inicio": val(s, f"J{r}"),
                    "Motivo y descripción": val(s, f"J{r+2}"), "Estatus actual": val(s, f"J{r+6}"),
                    "Sancionado / resuelto": val(s, f"K{r+10}"), "Sanción / resolución": val(s, f"W{r+10}")}
                if any(presente(d[k]) for k in ("Fecha de inicio", "Motivo y descripción", "Estatus actual", "Sanción / resolución")):
                    if s.row_dimensions[r].hidden:
                        out.avisos.append(f"Situación jurídica: renglón oculto con datos ({r}); no se importó.")
                    else:
                        juridica.append(d)
            out.secciones.setdefault("Situación jurídica", []).append({"Tipo": title, "Cantidad declarada": n})
        out.secciones["Situación jurídica"].extend(juridica)
        out.secciones["Situación jurídica"].append({"Tipo": "Relación con antecedentes declarada",
            "Respuesta": val(s, "BB459"), "Relación": val(s, "J461"), "Nombre": val(s, "Y461"),
            "Descripción": val(s, "J463")})
        if presente(val(s, "B469")):
            out.secciones["Situación jurídica"].append({"Tipo": "Comentario adicional", "Descripción": val(s, "B469")})
        inmuebles = []
        for r in range(111, 283, 19):
            f = {"Tipo": f"E{r}", "Titular(es)": f"R{r}", "%": f"AZ{r}", "Dirección": f"G{r+2}",
                 "Superficie terreno": f"K{r+4}", "Superficie construcción": f"Z{r+4}",
                 "Propietario anterior": f"O{r+6}", "Valor de la operación": f"AR{r+6}",
                 "Fecha de adquisición": f"L{r+8}", "Forma de adquisición": f"BB{r+8}",
                 "Monto del enganche": f"K{r+10}", "Monto del adeudo": f"AC{r+10}",
                 "Fecha de liquidación": f"AX{r+10}", "Modificaciones": f"AD{r+12}",
                 "Monto de la modificación": f"AR{r+12}", "Uso": f"N{r+14}",
                 "Obtiene ganancias": f"BB{r+14}", "Monto mensual": f"N{r+16}",
                 "Forma de recibir ganancias": f"AP{r+16}"}
            d = row(e, f)
            if any(presente(d[k]) for k in ("Tipo", "Dirección", "Propietario anterior", "Valor de la operación")):
                if e.row_dimensions[r].hidden:
                    out.avisos.append(f"Inmuebles: ficha oculta con datos ({r}); no se importó.")
                else:
                    inmuebles.append(d)
        out.secciones["Inmuebles"] = inmuebles
        vehiculos = []
        for r in range(305, 423, 13):
            f = {"Marca": f"F{r}", "Submarca": f"Y{r}", "Modelo (año)": f"AQ{r}",
                 "Propietario anterior": f"O{r+2}", "Valor de la operación": f"AR{r+2}",
                 "Fecha de adquisición": f"L{r+4}", "Forma de adquisición": f"BB{r+4}",
                 "Monto del enganche": f"K{r+6}", "Monto del adeudo": f"AE{r+6}",
                 "Fecha de liquidación": f"AX{r+6}", "Uso": f"N{r+8}",
                 "Obtiene ganancias": f"BB{r+8}", "Monto mensual": f"N{r+10}",
                 "Forma de recibir ganancias": f"AP{r+10}"}
            d = row(e, f)
            if any(presente(d[k]) for k in ("Marca", "Submarca", "Propietario anterior", "Valor de la operación")):
                if e.row_dimensions[r].hidden:
                    out.avisos.append(f"Vehículos: ficha oculta con datos ({r}); no se importó.")
                else:
                    vehiculos.append(d)
        out.secciones["Vehículos"] = vehiculos
        for title, start, stop, count in (("Activos financieros", 464, 483, "BB458"),
                                         ("Pasivos financieros", 560, 589, "BB554")):
            records = append_rows(title, e, {"Últimos 4 dígitos": "H", "Tipo": "T", "Institución": "AE",
                "Saldo final": "AT"}, range(start, stop, 2), ("Últimos 4 dígitos", "Tipo", "Institución", "Saldo final"))
            for d in records:
                digits = re.sub(r"\D", "", texto(d["Últimos 4 dígitos"]))
                d["Últimos 4 dígitos"] = digits[-4:].zfill(4) if digits else texto(d["Últimos 4 dígitos"])
            declared = val(e, count)
            declared = 0 if normalizar(declared) == "ninguno" else declared
            if isinstance(declared, int) and declared != len(records):
                out.avisos.append(f"{title}: {declared} declarados y {len(records)} registros con datos.")
        for title, sh, count in (("Hijos", s, "BB41"), ("Hermanos", s, "BB77"),
              ("Dependientes económicos", s, "BB103"), ("Inmuebles", e, "BB108"), ("Vehículos", e, "BB302")):
            declared = val(sh, count)
            declared = 0 if normalizar(declared) == "ninguno" else declared
            if isinstance(declared, int) and declared != len(out.secciones[title]):
                out.avisos.append(f"{title}: {declared} declarados y {len(out.secciones[title])} registros con datos.")
        if not all(presente(out.personales[k]) for k in PERSONALES[:2]):
            raise ValueError("No se encontraron nombre y apellido paterno en la evaluación.")
        return out
    finally:
        w.close()


def pago(adquisicion):
    n = normalizar(adquisicion)
    return "Crédito" if "credito" in n else "Contado" if "contado" in n else None


def vinculos_origen(evaluacion):
    """Mismo orden para la tabla, el plan de búsqueda y la revisión de cargos."""
    sec = evaluacion.secciones
    rows = []
    for r in sec.get("Referencias", []):
        rows.append(({"Tipo Relación": r.get("Tipo de referencia"), "Especifique": r.get("Relación"),
            "Nombre": r.get("Nombre"), "Fuente(s)": FUENTE,
            "Observaciones": observaciones(r, ("Tipo de referencia", "Relación", "Nombre"))}, None))
    for title, relation, kind in (("Hijos", "Hijo(a)", "Familiar"), ("Padres", None, "Familiar"),
            ("Hermanos", "Hermano(a)", "Familiar"), ("Dependientes económicos", None, "Dependiente económico")):
        for r in sec.get(title, []):
            rows.append(({"Tipo Relación": kind, "Especifique": relation or r.get("Relación"),
                "Nombre": r.get("Nombre"), "Fuente(s)": FUENTE,
                "Observaciones": observaciones(r, ("Nombre", "Relación"))}, r.get("Edad")))
    def orden(item):
        tipo = normalizar(item[0].get("Tipo Relación"))
        return 0 if "famil" in tipo or "dependiente" in tipo else 1 if "personal" in tipo else 2 if "labor" in tipo else 3
    yield from sorted(rows, key=orden)


def candidato_vinculo(row, edad):
    """Sólo nombres utilizables; no buscar menores declarados ni marcadores."""
    nombre = unicodedata.normalize("NFC", " ".join(texto(row.get("Nombre")).split()))
    palabras = nombre.split()
    try:
        if edad is not None and float(edad) < 18:
            return "", "Menor de edad declarado"
    except (TypeError, ValueError):
        pass
    if (len(palabras) < 2 or any(c.isdigit() for c in nombre)
            or not all(c.isalpha() or c in " .'-’" for c in nombre)
            or normalizar(nombre) in ("no aplica", "no sabe", "no disponible", "sin dato",
                "sin datos", "no proporciona", "no especificado", "no recuerda", "n/a")):
        return "", "Nombre insuficiente o no disponible"
    return normalizar_nomina(nombre), ""


def plan_vinculos(evaluacion):
    """Conserva los índices de filas, pero agrupa cada consulta nominal repetida."""
    plan = {}
    origen = list(vinculos_origen(evaluacion))
    excluidos = {normalizar_nomina(texto(row.get("Nombre")))
                 for row, edad in origen if candidato_vinculo(row, edad)[1] == "Menor de edad declarado"}
    for i, (row, edad) in enumerate(origen):
        consulta, _ = candidato_vinculo(row, edad)
        if consulta and consulta not in excluidos:
            plan.setdefault(consulta, []).append(i)
    return plan


def coincidencia_nominal(a, b):
    x, y = normalizar(a), normalizar(b)
    return bool(x and y and (x == y or (len(x.split()) >= 3 and sorted(x.split()) == sorted(y.split()))))


def revisar_resultado_vinculo(nombre, resultado):
    """Devuelve únicamente candidatos nominales exactos, nunca los sueldos."""
    if resultado is None:
        return "Pendiente de consulta", []
    if resultado.consulta != normalizar_nomina(nombre):
        return "Respuesta no correlacionada", []
    if resultado.estado == "SIN RESULTADOS" and resultado.total == 0 and not resultado.detalles:
        return "Sin coincidencias en Nómina APF", []
    if (resultado.estado != "ENCONTRADO" or type(resultado.total) is not int
            or resultado.total <= 0 or resultado.total != len(resultado.detalles)):
        return "Consulta no verificada; reintenta", []
    candidatos = []
    for fila in resultado.detalles:
        if not coincidencia_nominal(fila.get("nombre"), nombre):
            continue
        institucion, puesto = texto(fila.get("institution")), texto(fila.get("puesto"))
        if institucion and puesto and resultado.fecha:
            candidatos.append(CargoVinculo(texto(fila["nombre"]), institucion, puesto, resultado.fecha))
    if not candidatos:
        return "Sin coincidencia nominal exacta con institución y puesto", []
    if len(candidatos) > 1:
        return "Varias coincidencias exactas; verifica y elige un cargo", candidatos
    return ("Coincidencia nominal exacta; requiere confirmación" if normalizar(candidatos[0].nombre) == normalizar(nombre) else "Nombre en otro orden; verifica identidad antes de elegir"), candidatos


def tipo_vehiculo(r):
    if presente(r.get("Tipo")):
        return r["Tipo"]
    n = normalizar(" ".join(texto(r.get(k)) for k in ("Marca", "Submarca")))
    for patron, etiqueta in ((r"\b(?:motocicleta|moto|motociclo|scooter)\b", "Motocicleta"), (r"\bcamioneta\b", "Camioneta"), (r"\bcamion\b", "Camión"), (r"\bremolque\b", "Remolque"), (r"\bbicicleta\b", "Bicicleta")):
        if re.search(patron, n):
            return etiqueta
    return "Automóvil"


def mapear(evaluacion, *, cargos=None):
    sec = evaluacion.secciones
    result = dict.fromkeys(TABLAS)
    links = []
    elegibles = {i for indices in plan_vinculos(evaluacion).values() for i in indices} if cargos else set()
    for i, (row, edad) in enumerate(vinculos_origen(evaluacion)):
        cargo = (cargos or {}).get(i)
        if (i in elegibles and isinstance(cargo, CargoVinculo)
                and coincidencia_nominal(row.get("Nombre"), cargo.nombre)
                and cargo.institucion and cargo.puesto and cargo.fecha):
            row["Institución actual"] = cargo.institucion
            row["Puesto actual"] = cargo.puesto
            row["Fuente(s)"] = (f"{FUENTE}; Nómina APF ({NOMINA_URL}, consulta {cargo.fecha})")
        links.append(row)
    result["Vínculos"] = links
    result["Cuentas Bancarias"] = [
        {"Tipo": r.get("Tipo"),
         "Institución": r.get("Institución"), "Ultimos 4 digitos": r.get("Últimos 4 dígitos"),
         "Saldo al Corte": r.get("Saldo final"), "Observacion": "; ".join(filter(None, (texto(r.get("Observación")), observaciones(r,
             ("Tipo", "Institución", "Últimos 4 dígitos", "Saldo final", "Observación"))))) or None}
        for title in ("Activos financieros", "Pasivos financieros") for r in sec.get(title, [])]
    result["Bienes inmuebles"] = [
        {"Tipo": r.get("Tipo"), "Situación": r.get("Titular(es)"), "%": r.get("%"), "M2": r.get("Superficie terreno"),
         "Forma adquisición": r.get("Forma de adquisición"), "Transmisor": r.get("Propietario anterior"),
         "Valor/Renta": r.get("Valor de la operación"), "Forma de pago": pago(r.get("Forma de adquisición")), "Ubicación": r.get("Dirección"),
         "Periodo de tiempo": r.get("Fecha de adquisición"), "Fuente(s)": FUENTE,
         "Observación": observaciones(r, ("Tipo", "Titular(es)", "%", "Superficie terreno", "Forma de adquisición",
             "Propietario anterior", "Valor de la operación", "Dirección", "Fecha de adquisición"))}
        for r in sec.get("Inmuebles", [])]
    result["Vehículos"] = [
        {"Tipo": tipo_vehiculo(r), "Marca": r.get("Marca"), "Modelo": r.get("Submarca"), "Año": r.get("Modelo (año)"),
         "Forma Adquisición": r.get("Forma de adquisición"), "Transmisor": r.get("Propietario anterior"),
         "Valor": r.get("Valor de la operación"), "Forma de pago": pago(r.get("Forma de adquisición")), "Fecha Adquisición": r.get("Fecha de adquisición"),
         "Fuente(s)": FUENTE, "Observación": observaciones(r, ("Tipo", "Marca", "Submarca", "Modelo (año)",
              "Forma de adquisición", "Propietario anterior", "Valor de la operación", "Fecha de adquisición"))}
        for r in sec.get("Vehículos", [])]
    return result


def _celda(cell, value):
    cell.value = value if presente(value) else None
    if isinstance(cell.value, str):
        cell.data_type = "s"  # Evitar interpretar texto del expediente como fórmula.


def _plantilla(w):
    for sh in w:
        if all(name in sh.tables for name in ("DatosGen", *(v[0] for v in TABLAS.values()))):
            for title, (name, headers) in TABLAS.items():
                t = sh.tables[name]
                if tuple(normalizar(c.name) for c in t.tableColumns) != tuple(normalizar(h) for h in headers):
                    raise ValueError(f"La tabla {title} no tiene los encabezados esperados.")
            a,b,c,d = range_boundaries(sh.tables["DatosGen"].ref)
            if d-b != len(PERSONALES) or c-a != 1 or any(
                normalizar(sh.cell(b+i+1, a-1).value) != normalizar(label)
                for i,label in enumerate(PERSONALES)):
                raise ValueError("La tabla de datos personales no coincide con la cédula compatible.")
            if normalizar(sh["C3"].value) != "fotografia":
                raise ValueError("No se reconoce el espacio de fotografía de la cédula.")
            return sh
    raise ValueError("No se encontraron las tablas requeridas de Cédula v1.0.")


def validar_plantilla(path):
    if Path(path).suffix.lower() != ".xlsx":
        raise ValueError("La plantilla de cédula debe ser .xlsx.")
    w = _leer_libro(path, datos=False)
    try:
        sh = _plantilla(w)
        warnings_ = []
        a,b,c,d = range_boundaries(sh.tables["DatosGen"].ref)
        if any(sh.cell(r,c).value is not None for r in range(b+1,d+1)):
            warnings_.append("La segunda columna de DatosGen contiene datos no mapeados y se conservará.")
        for t in sh.tables.values():
            if t.name in {"DatosGen", "TrayAcad", "TrayLab", *(v[0] for v in TABLAS.values())}:
                continue
            a,b,c,d = range_boundaries(t.ref)
            if any(sh.cell(r,col).value is not None for r in range(b+1,d+1) for col in range(a,c+1)):
                warnings_.append(f"La plantilla contiene datos en {t.name}, sección no solicitada. Se conservarán; revisa que no sean de otro expediente.")
        return warnings_
    finally:
        w.close()


def _llenar_tabla(sh, table, rows, headers):
    a,b,c,d = range_boundaries(table.ref)
    end = max(d, b + len(rows), b + 1)
    if end > d:
        # Tablas lado a lado: ampliar hacia abajo sin insertar filas globales.
        for r in range(d+1, end+1):
            for col in range(a,c+1):
                target = sh.cell(r, col)
                if isinstance(target, MergedCell) or target.value is not None :
                    raise ValueError(f"No hay espacio libre para ampliar {table.name}.")
                for other in sh.tables.values():
                    if other.name != table.name:
                        x,y,z,t = range_boundaries(other.ref)
                        if x <= col <= z and y <= r <= t:
                            raise ValueError(f"La ampliación de {table.name} invadiría otra tabla.")
                target._style = copy(sh.cell(d, col)._style)
        table.ref = f"{get_column_letter(a)}{b}:{get_column_letter(c)}{end}"
        if table.autoFilter:
            table.autoFilter.ref = table.ref
    # Una plantilla puede tener filas ocultas y filtros preexistentes. Mostrar
    # sólo las filas con datos nuevos; las filas vacías no cambian su visibilidad.
    if rows and table.autoFilter:
        table.autoFilter.filterColumn = []
        table.autoFilter.ref = table.ref
    for r in range(b+1, b+len(rows)+1):
        dimension = sh.row_dimensions[r]
        dimension.hidden = False
        if dimension.height == 0:
            dimension.height = sh.sheet_format.defaultRowHeight or 15
    for r in range(b+1, end+1):
        record = rows[r-b-1] if r-b-1 < len(rows) else {}
        for i,key in enumerate(headers):
            cell = sh.cell(r,a+i)
            value = record.get(key)
            if normalizar(key) in ("fecha de corte", "fecha adquisicion", "periodo de tiempo"):
                if isinstance(value, datetime):
                    value = value.date()
                if isinstance(value, date):
                    cell.number_format = "dd/mm/yyyy"
                elif isinstance(value, str):
                    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
                        try:
                            value = datetime.strptime(value, fmt).date()
                            cell.number_format = "dd/mm/yyyy"
                            break
                        except ValueError:
                            pass
            _celda(cell, value)
            if key == "%" and isinstance(cell.value, (int, float)):
                cell.number_format = "0.0%"
            elif es_monetario(key):
                cell.number_format = FORMATO_CONTABLE


def exportar(plantilla, destino, evaluacion, foto=None, *, cargos=None):
    """Escribe solo los datos personales y las cuatro tablas solicitadas."""
    plantilla, destino = Path(plantilla), Path(destino)
    if plantilla.resolve() == destino.resolve() or destino.suffix.lower() != ".xlsx":
        raise ValueError("Guarda una copia .xlsx distinta de la plantilla.")
    w = _leer_libro(plantilla, datos=False)
    try:
        sh = _plantilla(w)
        a,b,_,_ = range_boundaries(sh.tables["DatosGen"].ref)
        for i,k in enumerate(PERSONALES):
            _celda(sh.cell(b+i+1,a), evaluacion.personales.get(k))
        for title, rows in mapear(evaluacion, cargos=cargos).items():
            name, headers = TABLAS[title]
            _llenar_tabla(sh, sh.tables[name], rows, headers)
        # Las cédulas profesionales son los únicos datos académicos extraídos.
        # TrayLab debe quedar vacía; las demás columnas académicas son manuales.
        if evaluacion.secciones.get("Cédulas profesionales") and "TrayAcad" not in sh.tables:
            raise ValueError("La plantilla no contiene la tabla TrayAcad para las cédulas profesionales.")
        if "TrayAcad" in sh.tables:
            table = sh.tables["TrayAcad"]
            headers = tuple(c.name for c in table.tableColumns)
            key = next((h for h in headers if normalizar(h) == "cedula"), None)
            if not key:
                raise ValueError("No se reconoce la columna Cédula en TrayAcad.")
            _llenar_tabla(sh, table, [{key: r["Cedula"]} for r in evaluacion.secciones.get("Cédulas profesionales", [])], headers)
        if "TrayLab" in sh.tables:
            table = sh.tables["TrayLab"]
            _llenar_tabla(sh, table, [], tuple(c.name for c in table.tableColumns))
        # El formato tiene una imagen de ejemplo; jamás reutilizarla para otra persona.
        def region(img):
            marker = getattr(img.anchor, "_from", None)
            return marker is not None and 1 <= marker.col <= 9 and 3 <= marker.row <= 13
        old_photo = next((img for img in sh._images if region(img)), None)
        sh._images = [img for img in sh._images if not region(img)]
        if foto:
            # Una imagen incrustada con ancla de dos celdas se estira cuando
            # cambia la altura de las filas o el tamaño de sus columnas.
            # Usar un lienzo proporcional y una extensión física fija.
            with Image.open(BytesIO(foto)) as portrait:
                width, height = 149, 186
                fitted = ImageOps.pad(ImageOps.exif_transpose(portrait).convert("RGB"),
                                      (width, height), color="white")
                buffer = BytesIO()
                fitted.save(buffer, format="PNG")
                buffer.seek(0)
            img = ExcelImage(buffer)
            marker = copy(old_photo.anchor._from) if old_photo else AnchorMarker(col=2, row=4)
            img.anchor = OneCellAnchor(_from=marker, ext=XDRPositiveSize2D(
                cx=pixels_to_EMU(width), cy=pixels_to_EMU(height)))
            sh.add_image(img)
        # Escritura atómica: no dejar un resultado parcialmente generado.
        import tempfile
        import os
        fd, temp = tempfile.mkstemp(suffix=".xlsx", dir=destino.parent)
        os.close(fd)
        try:
            w.save(temp)
            os.replace(temp, destino)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    finally:
        w.close()


class _SinRedireccion(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, "Redirección no permitida", headers, fp)


def _get(url, accept, max_bytes):
    req = Request(url, headers={"Accept": accept}, method="GET")
    try:
        with build_opener(_SinRedireccion()).open(req, timeout=25) as r:
            data = r.read(max_bytes+1)
            if len(data) > max_bytes:
                raise ValueError("La respuesta supera el tamaño permitido.")
            return data
    except HTTPError as exc:
        if exc.code == 404 and url.startswith(FOTOS):
            return b""
        raise ValueError(f"El servicio respondió HTTP {exc.code}.") from None


def url_foto(nopersonal):
    value = str(nopersonal)
    if not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError("Identificador del directorio no válido.")
    return FOTOS + value[-5:] + ".jpg"


def buscar_foto(personales, get=_get):
    """Solo buscar el nombre de la persona evaluada, nunca contactos o familiares.

    Una coincidencia nominal no prueba identidad: se propone una imagen sólo
    ante una coincidencia exacta única. El operador puede excluirla antes de exportar.
    """
    keys = ("Nombre(s)", "Apellido Paterno", "Apellido Materno")
    criterios = [normalizar(personales.get(k)) for k in keys]
    if not all(criterios):
        return None, None, "Se requieren nombre y ambos apellidos para proponer fotografía."
    parts = [quote(v, safe="") for v in criterios]
    query = f"{DIRECTORIO}/sps/{'/'.join(parts)}/00000000/%20/"
    raw = get(query, "application/json", 2_000_000)
    response = json.loads(raw) if raw.strip() else []
    if response is None:
        response = []
    if isinstance(response, dict):
        response = [response]
    if not isinstance(response, list):
        raise ValueError("Respuesta inesperada del directorio.")
    fields = ("nombre", "paterno", "materno")
    exact = [r for r in response if isinstance(r, dict)
             and [normalizar(r.get(k)) for k in fields] == criterios]
    if len(exact) != 1:
        return None, None, "Sin coincidencia nominal única; no se incorporó fotografía."
    match = exact[0]
    image_url = url_foto(match.get("nopersonal"))
    raw = get(image_url, "image/jpeg,image/png", 4_000_000)
    if not raw:
        return None, match, "El directorio no tiene fotografía disponible."
    with Image.open(BytesIO(raw)) as image:
        if image.width * image.height > 12_000_000:
            raise ValueError("La fotografía supera el tamaño permitido.")
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((450, 560))
        result = BytesIO()
        image.save(result, format="PNG")
    return result.getvalue(), match, "Fotografía propuesta por coincidencia nominal única. Verifica identidad."

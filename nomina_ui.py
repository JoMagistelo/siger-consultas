"""Pestaña Nómina APF y ventana de detalle de coincidencias."""
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from core import importar_archivo
from nomina import Resultado, preparar_nombres, normalizar, ejecutar_lote, exportar_nomina


class NominaTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=18)
        self.app = app
        self.resultados = []
        self.avisos = queue.Queue()
        self.cancelar = threading.Event()
        self.ejecutando = False
        self.visible = tk.BooleanVar(value=False)
        ttk.Label(self, text="Nómina Transparente APF",
                  font=("Segoe UI Semibold", 22)).pack(anchor="w")
        ttk.Label(self, text="Pega un nombre por línea. Doble clic en un resultado verde para ver todas las coincidencias.").pack(anchor="w", pady=(4, 8))
        barra = ttk.Frame(self)
        barra.pack(fill="x", pady=(0, 6))
        self.copiar = ttk.Button(barra, text="Usar personas de SIGER", command=self._copiar)
        self.copiar.pack(side="left")
        self.importar = ttk.Button(barra, text="Importar archivo", command=self._importar)
        self.importar.pack(side="left", padx=8)
        ttk.Checkbutton(barra, text="Mostrar navegador (diagnóstico)", variable=self.visible).pack(side="right")
        self.entrada = tk.Text(self, height=7, bg="white", fg="#233449", font=("Segoe UI", 11), undo=True, padx=10, pady=8)
        self.entrada.pack(fill="x")
        marco = ttk.Frame(self)
        marco.pack(fill="both", expand=True, pady=10)
        self.tabla = ttk.Treeview(marco, columns=("nombre", "estado", "total", "nota"), show="headings")
        for c, titulo, ancho in [
            ("nombre", "Nombre consultado", 350), ("estado", "Resultado", 145),
            ("total", "Núm.", 70), ("nota", "Observación", 280)]:
            self.tabla.heading(c, text=titulo)
            self.tabla.column(c, width=ancho, minwidth=55, stretch=c in ("nombre", "nota"))
        self.tabla.tag_configure("OK", background="#E6F5EB")
        self.tabla.tag_configure("ERR", background="#FDEDED")
        self.tabla.tag_configure("RUN", background="#FFF1D3")
        self.tabla.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(marco, command=self.tabla.yview)
        scroll.pack(side="right", fill="y")
        self.tabla.configure(yscrollcommand=scroll.set)
        self.tabla.bind("<Double-1>", self._detalle)
        self.tabla.bind("<Return>", self._detalle)
        acciones = ttk.Frame(self)
        acciones.pack(fill="x")
        self.iniciar = ttk.Button(acciones, text="Consultar lista", command=self._iniciar)
        self.iniciar.pack(side="left")
        self.detener = ttk.Button(acciones, text="Detener", command=self._detener, state="disabled")
        self.detener.pack(side="left", padx=8)
        ttk.Button(acciones, text="Ver coincidencias", command=self._detalle).pack(side="left")
        ttk.Button(acciones, text="Exportar Excel", command=self._exportar).pack(side="left", padx=8)
        self.estado = ttk.Label(self, text="Listo. No se requiere sesión de SIGER.")
        self.estado.pack(anchor="w", pady=7)
        self.after(150, self._eventos)

    def _copiar(self):
        if not self.app.ejecutando:
            self.app._preparar_vista()
        nombres = [normalizar(" ".join((r.nombre, r.paterno, r.materno)))
                   for r in self.app.registros if r.tipo == "PERSONA" and r.estado != "REVISAR"]
        nombres = [n for n in nombres if len(n.split()) >= 2]
        if not nombres:
            messagebox.showinfo("Nómina APF", "No hay personas válidas en SIGER.", parent=self)
            return
        actuales = self.entrada.get("1.0", "end").strip()
        unidos = preparar_nombres(actuales + "\n" + "\n".join(nombres))
        self.entrada.delete("1.0", "end")
        self.entrada.insert("1.0", "\n".join(unidos))

    def _importar(self):
        ruta = filedialog.askopenfilename(parent=self, filetypes=[("Listas", "*.xlsx *.csv *.txt")])
        if ruta:
            try:
                actuales = self.entrada.get("1.0", "end").strip()
                unidos = preparar_nombres(actuales + "\n" + "\n".join(importar_archivo(ruta)))
                self.entrada.delete("1.0", "end")
                self.entrada.insert("1.0", "\n".join(unidos))
            except Exception as exc:
                messagebox.showerror("Importación", str(exc), parent=self)

    def _iniciar(self):
        if self.ejecutando:
            return
        nombres = preparar_nombres(self.entrada.get("1.0", "end"))
        if not nombres:
            messagebox.showinfo("Nómina APF", "Ingresa al menos un nombre.", parent=self)
            return
        anteriores = {r.consulta: r for r in self.resultados}
        self.resultados = [anteriores.get(n, Resultado(n)) for n in nombres]
        self.tabla.delete(*self.tabla.get_children())
        for i in range(len(self.resultados)):
            self._fila(i)
        pendientes = [(i, r.consulta) for i, r in enumerate(self.resultados)
                      if r.estado not in ("ENCONTRADO", "SIN RESULTADOS")]
        if not pendientes:
            if not messagebox.askyesno("Nómina APF", "La lista ya fue consultada. ¿Actualizar todos los resultados?", parent=self):
                return
            self.resultados = [Resultado(n) for n in nombres]
            pendientes = list(enumerate(nombres))
            for i in range(len(nombres)):
                self._fila(i)
        self.ejecutando = True
        self.cancelar.clear()
        self.entrada.configure(state="disabled")
        for b in (self.copiar, self.importar, self.iniciar):
            b.state(["disabled"])
        self.detener.state(["!disabled"])
        self.estado.configure(text="Abriendo navegador independiente...")
        threading.Thread(target=ejecutar_lote, args=(pendientes, self.cancelar, self.avisos, self.visible.get()), daemon=True).start()

    def _detener(self):
        self.cancelar.set()
        self.estado.configure(text="Deteniendo al finalizar la consulta en curso...")
        self.detener.state(["disabled"])

    def _fila(self, i):
        r = self.resultados[i]
        tag = {"ENCONTRADO": "OK", "ERROR": "ERR", "CONSULTANDO": "RUN"}.get(r.estado, "")
        vals = (r.consulta, r.estado, "" if r.total is None else r.total, r.observacion)
        if self.tabla.exists(str(i)):
            self.tabla.item(str(i), values=vals, tags=(tag,))
        else:
            self.tabla.insert("", "end", iid=str(i), values=vals, tags=(tag,))

    def _eventos(self):
        try:
            while True:
                clase, datos = self.avisos.get_nowait()
                if clase == "fase":
                    if not self.cancelar.is_set():
                        self.estado.configure(text=datos)
                elif clase == "trabajando":
                    self.resultados[datos].estado = "CONSULTANDO"
                    self._fila(datos)
                    self.estado.configure(text=f"Consultando: {self.resultados[datos].consulta}")
                elif clase == "fila":
                    i, r = datos
                    self.resultados[i] = r
                    self._fila(i)
                    self.estado.configure(text=f"{r.consulta}: {r.estado}")
                elif clase == "error":
                    self.estado.configure(text=datos)
                    messagebox.showerror("Nómina APF", datos, parent=self)
                elif clase == "fin":
                    self.ejecutando = False
                    self.entrada.configure(state="normal")
                    for b in (self.copiar, self.importar, self.iniciar):
                        b.state(["!disabled"])
                    self.detener.state(["disabled"])
                    for i, r in enumerate(self.resultados):
                        if r.estado == "CONSULTANDO":
                            r.estado = "PENDIENTE"
                            self._fila(i)
                    encontrados = sum(r.estado == "ENCONTRADO" for r in self.resultados)
                    pendientes = sum(r.estado == "PENDIENTE" for r in self.resultados)
                    errores = sum(r.estado == "ERROR" for r in self.resultados)
                    self.estado.configure(text=f"Con coincidencias: {encontrados} | Pendientes: {pendientes} | Errores: {errores}")
        except queue.Empty:
            pass
        self.after(150, self._eventos)

    def _detalle(self, event=None):
        if event is not None and event.type == tk.EventType.ButtonPress:
            item = self.tabla.identify_row(event.y)
            if not item:
                return
            self.tabla.selection_set(item)
        seleccion = self.tabla.selection()
        if not seleccion:
            return
        r = self.resultados[int(seleccion[0])]
        if not r.detalles:
            return
        ventana = tk.Toplevel(self)
        ventana.title(f"Nómina APF — {r.consulta}")
        ventana.geometry("1040x480")
        ventana.minsize(650, 300)
        caja = ttk.Frame(ventana, padding=14)
        caja.pack(fill="both", expand=True)
        ttk.Label(caja, text=f"{r.consulta} · {r.total} coincidencias",
                  font=("Segoe UI Semibold", 14)).pack(anchor="w")
        ttk.Label(caja, text="Coincidencias por nombre; verifica la identidad y posibles homónimos.").pack(anchor="w", pady=5)
        marco = ttk.Frame(caja)
        marco.pack(fill="both", expand=True)
        columnas = ("nombre", "institucion", "puesto", "bruto", "neto")
        tabla = ttk.Treeview(marco, columns=columnas, show="headings")
        for c, titulo, ancho in zip(columnas, ("Nombre", "Institución", "Puesto", "Bruto mensual", "Neto estimado"), (260, 400, 420, 140, 140)):
            tabla.heading(c, text=titulo)
            tabla.column(c, width=ancho, stretch=False)
        def dinero(v):
            return "" if v is None else f"${v:,.2f}"
        for d in r.detalles:
            tabla.insert("", "end", values=(d["nombre"], d["institution"], d["puesto"], dinero(d["sueldoBruto"]), dinero(d["sueldoNeto"])))
        sy = ttk.Scrollbar(marco, command=tabla.yview)
        sx = ttk.Scrollbar(marco, orient="horizontal", command=tabla.xview)
        tabla.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        tabla.grid(row=0, column=0, sticky="nsew")
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        marco.rowconfigure(0, weight=1)
        marco.columnconfigure(0, weight=1)
        detalle = tk.Text(caja, height=5, wrap="word", font=("Segoe UI", 10))
        detalle.pack(fill="x", pady=6)
        detalle.configure(state="disabled")
        def mostrar(_event=None):
            sel = tabla.selection()
            if not sel:
                return
            d = r.detalles[tabla.index(sel[0])]
            detalle.configure(state="normal")
            detalle.delete("1.0", "end")
            detalle.insert("1.0", f'{d["nombre"]}\n{d["institution"]}\n{d["puesto"]}\nBruto: {dinero(d["sueldoBruto"])} | Neto: {dinero(d["sueldoNeto"])}')
            detalle.configure(state="disabled")
        tabla.bind("<<TreeviewSelect>>", mostrar)
        tabla.selection_set(tabla.get_children()[0])
        mostrar()
        ttk.Button(caja, text="Cerrar", command=ventana.destroy).pack(anchor="e")

    def _exportar(self):
        if not self.resultados:
            messagebox.showinfo("Nómina APF", "No hay consultas para exportar.", parent=self)
            return
        incluir = bool(self.app.registros) and messagebox.askyesno("Exportar", "¿Incluir también la hoja SIGER?", parent=self)
        ruta = filedialog.asksaveasfilename(parent=self, defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")], initialfile="resultados_nomina.xlsx")
        if ruta:
            try:
                exportar_nomina(self.resultados, ruta, self.app.registros if incluir else None)
                self.estado.configure(text=f"Excel guardado: {ruta}")
            except Exception as exc:
                messagebox.showerror("Exportación", str(exc), parent=self)

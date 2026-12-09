"""Componentes visuales institucionales, sin dependencias de los motores."""
from pathlib import Path
import sys
import flet as ft

GREEN = "#1F4D3A"
GREEN_DARK = "#163A2C"
GREEN_LIGHT = "#E8F0EC"
GOLD = "#B08D57"
GOLD_LIGHT = "#F4EEE5"
CREAM = "#F7F4EE"
ROW_ALT = "#FAFAF8"
DANGER = "#A63D40"
WHITE = "#FFFFFF"
VERSION = "0.5.0"
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
LOGO = ROOT / "assets" / "logo_gobierno_mexico.png"


def configure(page):
    page.title = "SIGER Consultas"
    page.window.width = 1180
    page.window.height = 660
    page.window.min_width = 920
    page.window.min_height = 560
    page.window.resizable = True
    page.window.maximizable = True
    page.window.prevent_close = True
    page.padding = 10
    style = ft.ButtonStyle(
        text_style=ft.TextStyle(size=11), icon_size=16,
        padding=ft.Padding.symmetric(horizontal=12, vertical=7),
        visual_density=ft.VisualDensity.COMPACT,
    )
    page.theme = ft.Theme(
        visual_density=ft.VisualDensity.COMPACT,
        filled_button_theme=ft.FilledButtonTheme(style=style),
        outlined_button_theme=ft.OutlinedButtonTheme(style=style),
        text_button_theme=ft.TextButtonTheme(style=style),
    )
    page.theme_mode = ft.ThemeMode.LIGHT
    page.bgcolor = ft.Colors.SURFACE


def header(title, help_handler):
    logo = (ft.Image(src=str(LOGO), width=108, height=42, fit=ft.BoxFit.CONTAIN)
            if LOGO.is_file() else ft.Icon(ft.Icons.DESCRIPTION_OUTLINED, color=GREEN, size=36))
    return [
        ft.Row([
            ft.Container(logo, width=116, height=46, alignment=ft.Alignment.CENTER),
            ft.Column([
                ft.Text("Secretaría Anticorrupción y Buen Gobierno", size=10, weight=ft.FontWeight.W_500),
                ft.Text("Dirección General de Evaluación de Confianza", size=9, weight=ft.FontWeight.W_500),
                ft.Text("Departamento de Investigación de Antecedentes", size=8, color=ft.Colors.ON_SURFACE_VARIANT),
            ], spacing=1, expand=True),
        ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
        ft.Divider(height=7),
        ft.Row([
            ft.Text(title, size=17, weight=ft.FontWeight.BOLD),
            ft.Container(expand=True),
            ft.Container(ft.Text(f"Versión {VERSION}", size=8, weight=ft.FontWeight.BOLD),
                         bgcolor=GOLD_LIGHT, padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                         border_radius=11),
            ft.IconButton(icon=ft.Icons.HELP_OUTLINE, tooltip="Ayuda", on_click=help_handler),
        ], spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER),
    ]


def button(text, handler=None, *, icon=None, gold=False, disabled=False):
    return ft.FilledButton(content=text, icon=icon, on_click=handler,
                           disabled=disabled, bgcolor=GOLD if gold else GREEN, color=WHITE)


def metric(label, value):
    return ft.Container(ft.Column([
        ft.Text(label, size=9, color=GREEN_DARK),
        value,
    ], spacing=2), bgcolor=CREAM, border_radius=7, padding=8, expand=True)


def status_color(status):
    return (GREEN if status == "ENCONTRADO" else DANGER if status in ("ERROR", "REVISAR")
            else GOLD if status == "CONSULTANDO" else ft.Colors.ON_SURFACE_VARIANT)


def status_background(status, index):
    return (GREEN_LIGHT if status == "ENCONTRADO" else "#FDEDED" if status in ("ERROR", "REVISAR")
            else GOLD_LIGHT if status == "CONSULTANDO" else ROW_ALT if index % 2 else WHITE)


def table_header(columns):
    return ft.Container(ft.Row([
        ft.Container(ft.Text(label, size=10, color=WHITE, weight=ft.FontWeight.W_600),
                     width=width, padding=5)
        for label, width in columns
    ], spacing=0), bgcolor=GREEN, border_radius=4)


def cell(value, width, *, color=None, handler=None, tooltip=None):
    value = "" if value is None else str(value)
    return ft.Container(ft.Text(value, size=10, color=color, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        width=width, padding=5, on_click=handler, tooltip=tooltip or value or None)


def notice(page, title, message, confirm=None):
    def accept(e):
        page.pop_dialog()
        if confirm:
            confirm()
    page.show_dialog(ft.AlertDialog(
        modal=True, title=ft.Text(title, size=15, weight=ft.FontWeight.BOLD, color=GREEN_DARK),
        content=ft.Text(message, size=11),
        actions=([ft.TextButton(content="Cancelar", on_click=lambda e: page.pop_dialog())] if confirm else [])
                + [button("Aceptar", accept)],
    ))

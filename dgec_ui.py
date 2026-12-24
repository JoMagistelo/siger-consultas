"""Componentes visuales institucionales, sin dependencias de los motores."""
import base64
from dgec_logo import LOGO_BASE64
import flet as ft

BURGUNDY = "#611232"
BURGUNDY_DARK = "#421023"
BURGUNDY_LIGHT = "#F1E5EA"
SURFACE = "#FAFAF9"
GREEN = "#1F4D3A"
GREEN_DARK = "#163A2C"
GREEN_LIGHT = "#E8F0EC"
GOLD = "#B08D57"
GOLD_LIGHT = "#F4EEE5"
CREAM = "#FAF9F6"
ROW_ALT = "#FAFAF8"
DANGER = "#A63D40"
WHITE = "#FFFFFF"
VERSION = "1.4.0"
APP_TITLE = "Sistema de Investigación de Antecedentes"


def configure(page):
    page.title = APP_TITLE
    page.window.width = 1180
    page.window.height = 660
    page.window.min_width = 920
    page.window.min_height = 560
    page.window.resizable = True
    page.window.maximizable = True
    page.window.prevent_close = True
    page.window.max_width = page.window.max_height = None
    page.window.maximized = False
    page.padding = 0
    style = ft.ButtonStyle(
        text_style=ft.TextStyle(size=11), icon_size=16,
        padding=ft.Padding.symmetric(horizontal=12, vertical=7),
        visual_density=ft.VisualDensity.COMPACT,
    )
    page.theme = ft.Theme(
        color_scheme_seed=BURGUNDY,
        visual_density=ft.VisualDensity.COMPACT,
        filled_button_theme=ft.FilledButtonTheme(style=style),
        outlined_button_theme=ft.OutlinedButtonTheme(style=style),
        text_button_theme=ft.TextButtonTheme(style=style),
    )
    page.theme_mode = ft.ThemeMode.LIGHT
    page.bgcolor = SURFACE
    page.scroll = None


def header(title, help_handler):
    logo = ft.Image(src=base64.b64decode(LOGO_BASE64), width=140, height=44, fit=ft.BoxFit.COVER)
    return [
        ft.Container(ft.Row([
            ft.Container(logo, width=152, height=52, bgcolor=SURFACE,
                         border_radius=6, alignment=ft.Alignment.CENTER),
            ft.Column([
                ft.Text("Secretaría Anticorrupción y Buen Gobierno", size=11,
                        weight=ft.FontWeight.W_600, color=WHITE),
                ft.Text("Dirección General de Evaluación de Confianza", size=10,
                        weight=ft.FontWeight.W_500, color=WHITE),
                ft.Text("Departamento de Investigación de Antecedentes", size=9, color="#F4E8EB"),
            ], spacing=1, expand=True),
        ], spacing=14, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=BURGUNDY, border_radius=7,
            border=ft.Border.only(bottom=ft.BorderSide(2, GOLD)),
            padding=ft.Padding.symmetric(horizontal=12, vertical=6)),
        ft.Divider(height=7),
        ft.Row([
            ft.Text(title, size=17, weight=ft.FontWeight.BOLD, color=BURGUNDY_DARK),
            ft.Container(expand=True),
            ft.Container(ft.Text(f"Versión {VERSION}", size=12, weight=ft.FontWeight.BOLD, color=WHITE),
                         bgcolor=BURGUNDY, padding=ft.Padding.symmetric(horizontal=14, vertical=6),
                         border_radius=8),
            ft.IconButton(icon=ft.Icons.HELP_OUTLINE, icon_size=18, width=30, height=30, padding=4,
                          tooltip="Ayuda", on_click=help_handler),
        ], spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER),
    ]


def paint_button(control, *, enabled, gold=False):
    """Flet mantiene los colores explícitos aunque disabled=True."""
    control.bgcolor = (GOLD if gold else BURGUNDY) if enabled else "#E5E5E5"
    control.color = (BURGUNDY_DARK if gold else WHITE) if enabled else "#777777"


def button(text, handler=None, *, icon=None, gold=False, disabled=False):
    control = ft.FilledButton(content=text, icon=icon, on_click=handler, disabled=disabled,
                              elevation=0)
    paint_button(control, enabled=not disabled, gold=gold)
    return control


def dialog_heading(title, icon=ft.Icons.INFO_OUTLINE):
    return ft.Container(ft.Row([
        ft.Icon(icon, color="#F1E3C9", size=22),
        ft.Text(title, size=16, weight=ft.FontWeight.BOLD, color=WHITE, expand=True),
    ], spacing=9), bgcolor=BURGUNDY, border_radius=7,
        border=ft.Border.only(bottom=ft.BorderSide(2, GOLD)),
        padding=ft.Padding.symmetric(horizontal=13, vertical=11))


def metric(label, value, handler):
    return ft.Container(ft.Column([
        ft.Text(label, size=9, color=BURGUNDY_DARK),
        value,
    ], spacing=2), bgcolor=CREAM, border_radius=7, padding=8, expand=True,
        border=ft.Border.all(2, CREAM), on_click=handler,
        tooltip=f"Filtrar: {label}. Pulsa de nuevo para quitar el filtro.")


def select_metric(card, active):
    card.bgcolor = BURGUNDY_LIGHT if active else CREAM
    card.border = ft.Border.all(2, BURGUNDY if active else CREAM)


def status_color(status):
    return (GREEN if status == "ENCONTRADO" else DANGER if status in ("ERROR", "REVISAR")
            else GOLD if status == "CONSULTANDO" else ft.Colors.ON_SURFACE_VARIANT)


def status_background(status, index):
    return (GREEN_LIGHT if status == "ENCONTRADO" else "#FDEDED" if status in ("ERROR", "REVISAR")
            else GOLD_LIGHT if status == "CONSULTANDO" else ROW_ALT if index % 2 else WHITE)


def table_header(columns):
    return ft.Container(ft.Row([
        ft.Container(ft.Text(label, size=10, color=WHITE, weight=ft.FontWeight.W_600),
                     expand=width, padding=5)
        for label, width in columns
    ], spacing=0), bgcolor=BURGUNDY_DARK, border_radius=4)


def cell(value, width, *, color=None, handler=None, tooltip=None):
    value = "" if value is None else str(value)
    return ft.Container(ft.Text(value, size=10, color=color, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        expand=width, padding=5, on_click=handler, tooltip=tooltip or value or None)


def notice(page, title, message, confirm=None):
    async def accept(e):
        page.pop_dialog()
        if confirm:
            confirm()
    page.show_dialog(ft.AlertDialog(
        modal=True, title=dialog_heading(title),
        content=ft.Text(message, size=11),
        actions=([ft.TextButton(content="Cancelar", on_click=lambda e: page.pop_dialog())] if confirm else [])
                + [button("Aceptar", accept)],
    ))


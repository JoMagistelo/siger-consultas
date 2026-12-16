# Complementos locales de la cédula

1. Carga la CSE, la plantilla, la HDG (PDF) y el RCE (PDF). La HDG y el RCE son
   opcionales. Cambiar la CSE elimina los complementos anteriores de la sesión.
2. Las hojas digitales se leen con PyMuPDF sin OCR. Para la HDG escaneada, el
   motor opcional PaddleOCR usa las cajas y textos obtenidos de una sola
   inferencia por página; no se manda el documento a ningún servicio.
3. El RCE se interpreta mediante la estructura Resumen/Detalle. Se cruzan
   cuentas ACTIVAS con los pasivos declarados por banco, tipo y últimos cuatro.
   Se mantiene el saldo CSE al coincidir; un crédito activo no declarado se
   añade con saldo RCE, incluso cero. La apertura conserva mes/año. Los
   registros cerrados sólo sirven para identificar posibles reposiciones si
   existe evidencia de reemplazo y un único crédito activo compatible.
   Dos cuentas activas distintas con la misma apertura no se fusionan a ciegas.
   Los servicios y líneas activas no bancarias se conservan como aparecen en
   el reporte. Una discrepancia no constituye por sí sola una omisión probada.
4. Revisa los metadatos, las alertas de identificación y las coincidencias de
   Nómina APF antes de exportar. No se consulta por nombres de menores.

## Preparar PaddleOCR en Windows

Desde la raíz de SIGER (Python 3.12/3.13 x64 recomendado):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements-ocr.txt
```

El lector usa los mismos modelos locales de Estado de Cuenta Engine:
`PP-OCRv5_mobile_det` y `latin_PP-OCRv5_mobile_rec`, con PaddleOCR 3.7,
PaddlePaddle 3.2.0 y PaddleX 3.7. Si ya tienes los modelos, reutiliza la carpeta
que contiene ambas subcarpetas:

```powershell
$env:PADDLEOCR_MODEL_ROOT = "C:\Proyectos\estado-cuenta-engine-master\models\paddleocr"
.\.venv\Scripts\python.exe app.py
```

Ajusta la ruta a la ubicación real de tus modelos; también se detecta la caché
local `~/.paddlex/official_models`. El lector no descarga modelos durante el
procesamiento. Si falta Paddle o un modelo, se informa del requisito y la
evaluación permanece cargada. El empaquetado portable con Paddle requiere
incluir dependencias y modelos y validarlo en Windows: este PR no lo habilita
automáticamente.

# Expedientes y PaddleOCR local

## Cargar un expediente

Utiliza **Cargar expediente** para seleccionar juntos los cuatro documentos, o
arrástralos desde el Explorador de Windows a la franja inferior de la aplicación:

- Evaluación socioeconómica (CSE: XLSM o XLSX).
- Formato de cédula (XLSX).
- Hoja de datos generales (HDG: PDF digital o escaneado).
- Reporte de crédito especial (RCE: PDF digital).

No es necesario que los archivos tengan un nombre específico. Se identifica
su contenido, no su extensión por sí sola. Se pueden cargar en cualquier
orden, incluso en varias tandas. Los duplicados ambiguos no se eligen
automáticamente. Si llegan primero los PDF, quedan pendientes hasta
comprobar la identidad con la CSE. Una CSE nueva no hereda los PDF de otra.
La descarga sólo se habilita con los cuatro documentos validados y las
advertencias de la plantilla confirmadas, si existen. La foto y los cargos
públicos siguen sujetos a disponibilidad y revisión.

El RCE digital conserva el saldo declarado cuando coincide y agrega los
pasivos activos faltantes. Una discrepancia no demuestra por sí sola una
omisión. Las cuentas cerradas sólo sirven como referencia de posibles
reposiciones. Los servicios y líneas activas no bancarias se conservan como
aparecen en el reporte.

## Preparar el OCR en Windows

Si el Python principal de SIGER no tiene un wheel compatible de PaddlePaddle
(por ejemplo, Python 3.14), **no instales requirements-ocr.txt en ese entorno
ni borres .venv**. Desde la raíz del proyecto:

```powershell
python -m pip install -r requirements.txt
.\PREPARAR_OCR.bat
.\INICIAR.bat
```

El preparador intenta reutilizar el entorno compatible de Estado de Cuenta
Engine, incluso su instalación en otra carpeta hermana (estado-cuenta-engine
o estado-cuenta-engine-master). Si no hay uno, crea .venv-ocr usando Python
3.12/3.13 x64 mediante el lanzador py. SIGER no cambia de intérprete:
el OCR puede ejecutarse en un proceso separado, sin guardar las imágenes
ni enviar documentos a la red.

El lector usa PaddleOCR 3.7, PaddlePaddle 3.2.0 y PaddleX 3.7, con
PP-OCRv5_mobile_det y latin_PP-OCRv5_mobile_rec. Se buscan los modelos en
las ubicaciones de ECE de ProgramData, LocalAppData, el caché
~/.paddlex/official_models y las carpetas de modelos de los proyectos.

Si el entorno OCR está en otra ruta, puedes indicar su Python y los modelos:

```powershell
$env:SIGER_OCR_PYTHON = "C:\Proyectos\estado-cuenta-engine-master\.venv\Scripts\python.exe"
$env:PADDLEOCR_MODEL_ROOT = "C:\Proyectos\estado-cuenta-engine-master\models\paddleocr"
.\PREPARAR_OCR.bat
.\INICIAR.bat
```

La ruta debe coincidir con la instalación real; no establezcas variables
si los modelos o Python ya se detectan. Si no tienes modelos locales,
puedes descargarlos explícitamente en la preparación, sin cargar documentos:

```powershell
.\PREPARAR_OCR.bat -DescargarModelos
```

Se descargan exclusivamente los seis archivos de inferencia oficiales,
verificando SHA-256. No se consulta ninguna fuente de modelos durante
el procesamiento de los PDF. Si falta el OCR, la HDG queda pendiente
y se indica cómo prepararlo.

El empaquetado portable completo de PaddleOCR requiere incluir el motor
y los modelos y validarlos específicamente en Windows. Este PR prepara
el funcionamiento desde código, sin reconstruir el EXE.

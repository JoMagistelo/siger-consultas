# Sistema de Consultas de Información · v1.2.1

## Interfaz Flet DGEC · 1.2.1

La interfaz predeterminada ahora usa Flet, con encabezado institucional, paleta y componentes compactos de la familia DGEC. SIGER y Nómina APF mantienen motores independientes y sus resultados al cambiar de pestaña. El botón **Importar Archivo** se reserva, deshabilitado, para la futura lectura del Excel de Estado de Cuenta Engine; por ahora se pueden pegar listas o reutilizar personas de SIGER en Nómina APF. La interfaz anterior sigue disponible con `python app.py --legacy-ui` para comparación y conserva su importación genérica.

Para probar en Windows: ejecuta `INSTALAR.bat` y luego `INICIAR.bat`. En Flet, pulsa el lápiz de la fila, selecciona el campo y guarda con Enter o Guardar. Haz doble clic en una fila para abrir los detalles del registro (en RPC se recuperan las coincidencias, evidencias y fichas bajo demanda). Las tablas muestran hasta 80 filas por página; los botones de paginación no limitan las consultas ni la exportación. Los resultados de Nómina se abren con doble clic o seleccionando una fila y pulsando Ver coincidencias. Las tarjetas KPI de ambas pestañas filtran la tabla; un segundo clic sobre la misma tarjeta quita el filtro. Los totales y el Excel conservan el lote completo. Los indicadores de sesión RPC son verde (formulario detectado), ámbar (esperando) y gris (desconectada).



Aplicación de escritorio para consultar **socios (personas)** y **razones sociales** en SIGER 2.0. Extrae el total de registros de la respuesta AJAX. **No confirma por sí sola la identidad de un socio.** El modo secuencial ya fue validado por el usuario contra la web real; el modo paralelo es experimental.

## Windows portátil (para quienes NO instalan Python)

Existe un flujo de GitHub Actions `Windows portable (sin instalar Python)` que construye `SIGER-Consultas-Windows-x64.zip` con el EXE, Playwright y Chromium integrado. Después de validarlo en Windows, se puede publicar como Release para descargarlo sin cuenta GitHub.

**Uso:** descargar el ZIP, extraer la carpeta completa, ejecutar `SIGER-Consultas.exe` e iniciar sesión manualmente. No requiere Python, pip, Playwright ni Chrome instalados. El usuario sigue necesitando Windows x64, conexión a Internet y cuenta válida de SIGER. El ejecutable no está firmado digitalmente.

Ver [Guía de distribución portátil](GUIA_PORTABLE.md) y [paso a paso para capturar las solicitudes de paginación y Revisar](GUIA_EXTRACCION.md).

**Alcance de esta primera versión:** búsquedas, edición de criterios, clasificación y exportación. Aún no incluye capturas automáticas, cronómetro ni extracción de detalles completos.

## Windows

1. Ejecuta `INSTALAR.bat` (Python 3.11+ recomendado; crea `.venv`).
2. Ejecuta `INICIAR.bat`.
3. Pulsa **Conectar Chrome**, inicia sesión manualmente si hace falta (CAPTCHA incluido) y entra a **Consulta pública**. Al detectar el formulario, la luz se vuelve **verde**.
4. Selecciona **PERSONA** o **EMPRESA**, pega una consulta por línea y observa la normalización en tiempo real.
5. Pulsa **Consultar lista**. El modo secuencial es el único expuesto en Flet; utiliza el selector de profundidad para decidir cuántas fichas recuperar.
6. Pulsa **Exportar Excel** cuando termine el lote. Si hay entradas repetidas con exactamente los mismos criterios, se envía una sola consulta y se aplica el mismo resultado a todas esas filas.

**Separación de nombres:** puedes introducir una sola palabra (nombre) o dos palabras (nombre y apellido paterno); los campos restantes se envían vacíos. A partir de tres palabras, las últimas dos son apellidos y todas las anteriores son nombre(s). Ejemplo: `JOSE LUIS CRUZ GOMEZ` → `JOSE LUIS | CRUZ | GOMEZ`. No se adivinan apellidos compuestos: **pulsa el lápiz de la fila en Flet (doble clic en una celda en la interfaz anterior)** (entrada completa, nombre(s), paterno o materno), edita el criterio, pulsa **Enter** para aceptar o **Cancelar** para descartar (Escape en la interfaz anterior). En empresas se edita la primera columna. Cada cambio invalida el resultado anterior de esa fila, de modo que se consulta el valor efectivamente corregido. Las correcciones se conservan mientras su línea original permanezca en el área de entrada. **En búsquedas de PERSONA puedes dejar en blanco cualquiera de las tres celdas individualmente** (Nombre(s), Paterno o Materno); la aplicación enviará ese campo vacío. Debe quedar al menos un criterio con texto para evitar una consulta sin filtros. La primera columna de origen y la razón social deben tener texto. También puedes pegar `MARIA JOSE | DE LA CRUZ | GOMEZ` o ` | CRUZ | ` (tres campos separados por `|`, aunque algunos estén vacíos). La vista previa evita buscar silenciosamente con campos incorrectos.

**Chrome y sesiones:** se intenta conectar a un Chrome habilitado en `127.0.0.1:9222`; un Chrome normal ya abierto **no permite** adjuntar Playwright retroactivamente. Si no existe esa conexión, se abre Chrome con perfil independiente persistente en `%LOCALAPPDATA%\SIGERConsultas\ChromeProfile`, que conserva la sesión y las preferencias **si SIGER no la caduca**. Es normal que el primer inicio exija iniciar sesión de nuevo. Por seguridad, no se lee ni copia el perfil principal de Chrome ni se extraen contraseñas o cookies. No se automatiza CAPTCHA. El indicador verde significa formulario disponible y ViewState presente, no una comprobación independiente del permiso del servidor.

Para iniciar **deliberadamente** un Chrome depurable con perfil aislado (opcional), cierra la instancia de ese perfil y ejecuta en PowerShell:

```powershell
& "$env:ProgramFiles\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1 --user-data-dir="$env:LOCALAPPDATA\SIGERConsultas\ChromeDepurable" "https://rpc.economia.gob.mx/siger2/xhtml/consulta/consultaPublica/consultaPublica.xhtml"
```

Chrome moderno no admite depuración remota del perfil predeterminado. No expongas el puerto 9222 fuera de tu equipo.

## Diagnóstico estructural RPC (desarrollo)

Ejecutar `DIAGNOSTICAR_RPC.bat` desde Windows con el entorno virtual instalado. Abre un navegador aislado y temporal; no reutiliza el perfil de Chrome ni la sesión de la aplicación. Iniciar sesión y resolver CAPTCHA manualmente, si corresponde.

La terminal indica el paso que debes realizar en la ventana del navegador. Cuando esté visible la pantalla solicitada, regresa a la terminal y pulsa Enter. Pulsa S para omitir un paso (por ejemplo, ficha restringida si no conoces una) o Q para finalizar y guardar lo capturado. No es necesario usar F12.

El informe se guarda en `%LOCALAPPDATA%\SIGERConsultas\Diagnostico\rpc_estructura.json` (la ruta exacta se imprime al terminar). No se guarda en Git ni se transmite automáticamente. El siguiente recorrido reemplaza ese archivo.

Solo se intenta registrar estructura de tablas, controles, encabezados de una lista permitida, paginadores, referencias de componentes PrimeFaces declaradas y banderas de avisos. No se capturan valores de formularios, textos de las filas, HTML completo, cookies, tokens, capturas de pantalla ni tráfico de red. Los identificadores de elementos también pueden contener datos inesperados: revisar el JSON y suprimir cualquier dato sensible antes de compartirlo. No compartir perfiles, HAR, credenciales ni expedientes. La captura de una pantalla no demuestra por sí sola que se hayan identificado todos los controles.

`VALIDAR.bat` ejecuta las pruebas unitarias sin contactar SIGER. `VALIDAR.bat --browser` añade una prueba sintética de la estructura y privacidad con Chromium instalado. No modifica el motor de consultas ni la versión de la aplicación.

## Extracción inteligente del RPC (1.2.1)

1. Conecta Chrome y pulsa **Consultar lista**. El selector de extracción permite elegir solo empresas y evidencias (0), extracción automática hasta 1, 5, 10, 20 o 30 coincidencias, o **Todas las fichas públicas (predeterminado)**. El botón beta de conteo paralelo se retiró de Flet.
2. Por cada criterio, se recupera el listado completo de empresas y sus capturas. Si el total está dentro del umbral elegido, el mismo trabajador consulta las fichas públicas y los socios de manera secuencial, reutilizando la vista comprobada. Cuando se supera el umbral, la revisión de fichas queda bajo demanda. No se pulsa el botón de pago.
3. Los resultados y fichas se publican en memoria de sesión conforme llegan. El doble clic permite revisar los datos ya recuperados mientras el lote sigue ejecutándose. La columna Datos locales indica cuántas fichas se han resuelto, incluidas las restricciones explícitas y los casos sin acceso a socios. El modal indica el estado de cada empresa.
4. **Ver socios** abre directamente los socios guardados de la empresa seleccionada, sin enviar solicitudes. **Ver detalle de la empresa** abre la ficha general; si todavía no existe en memoria, requiere sesión activa y trabajador libre. Se pueden filtrar nombres, apellidos y RFC visibles; el filtro recorre todos los socios recuperados y la vista presenta hasta 100 filas por página. Una coincidencia de nombre no acredita identidad y un RFC vacío no equivale a inexistencia. Los datos parciales se conservan con indicación de su estado. CURP y fecha de nacimiento siguen excluidos.
5. Cerrar Chrome no elimina los datos ya recuperados: pueden consultarse hasta cerrar la aplicación. Las fichas pendientes requieren una sesión activa; no se permite iniciar una segunda navegación concurrente mientras el trabajador está consultando. No se crea ninguna base de datos ni se persisten fichas o socios en archivos.
6. Las evidencias son capturas de la página completa del portal (no sólo del elemento de resultados ni del escritorio), con dimensión nativa y contenido desplazable incluido. Se conservan como PNG originales en carpetas únicas de %LOCALAPPDATA%\SIGERConsultas\EvidenciasRPC. **Ver evidencia** abre la captura de la página de la empresa seleccionada (o la primera página si no hay selección). El visor mantiene la proporción de la imagen, permite copiar la imagen al portapapeles de Windows mediante PowerShell local y descargar el PNG original sin reescalarlo. También permite abrirlo en el visor local. No se envían archivos a GitHub. El tamaño y el contenido final de una captura real deben comprobarse en Windows.
7. La extracción inicial puede tardar más cuando existen muchas fichas o páginas de socios. La velocidad depende del portal. Las fichas restringidas, los errores y los resultados incompletos se diferencian; no se reintentan indefinidamente. No se cambia Nómina APF, el formato del Excel, los permisos ni el procedimiento de autenticación.

Validar con `VALIDAR.bat` y opcionalmente `VALIDAR.bat --browser` si Chromium está instalado. Probar con una consulta autorizada de pocas coincidencias, revisar los socios durante el lote y cerrar Chrome tras terminar. Probar también un resultado de 57 empresas: con la opción predeterminada intentará recuperar todas las fichas públicas; selecciona Hasta 10 empresas si prefieres revisión bajo demanda. Comprobar copia de imagen en Word y descarga PNG. La validación real del portal permanece pendiente.

## Seguridad y límites

- El repositorio puede ser público: **nunca** publiques listas con personas reales, resultados ni datos privados. `.gitignore` excluye hojas de cálculo, CSV, TXT, perfiles, sesiones y entornos virtuales.
- Los resultados son `ENCONTRADO` (>0), `SIN RESULTADOS` (=0 verificado) y `ERROR` (red, login, XML, etc.). Una búsqueda por término parcial no demuestra relación societaria ni identidad.
- No se usa una conexión directa a una base de datos ni se evita el CAPTCHA. El procesamiento de SIGER puede tardar y las búsquedas deben respetar los límites del portal.
- **Motor histórico de conteo paralelo:** permanece en el código únicamente para compatibilidad y pruebas de regresión; ya no es una opción de la interfaz Flet.
- La luz verde indica disponibilidad del formulario de Consulta pública. Una sesión que caduca se detecta como error en las consultas.

Pruebas: `python -m unittest discover -s tests -v`.


## Validación y compilación local (repositorio privado)

- `INSTALAR.bat`: instala las dependencias en el entorno virtual local.
- `VALIDAR.bat`: comprueba sintaxis y ejecuta todas las pruebas unitarias, sin consultar el portal real.
- `VALIDAR.bat --browser`: añade el recorrido Playwright con datos ficticios e interceptación de red. Requiere Chromium de Playwright instalado (por ejemplo, `python -m playwright install chromium` en el entorno virtual).
- `COMPILAR.bat`: instala las herramientas de compilación y Chromium, valida el código, construye el EXE, ejecuta su autoprueba y genera el ZIP en `dist/`. No publica ni sube artefactos a GitHub.
- `INICIAR.bat`: inicia la aplicación.

GitHub Actions queda disponible únicamente bajo ejecución manual (workflow_dispatch). No se instala ningún runner propio, no se envían logs ni resultados de prueba a GitHub y no se modifican reglas de protección de ramas. Los checks históricos fallidos no son resultados de las pruebas locales; comprobar localmente antes de fusionar y no compartir expedientes ni perfiles.

### Diagnóstico comparativo de Nómina

Desde PowerShell, con el entorno virtual existente:

```powershell
.\.venv\Scripts\python.exe diagnosticar_nomina.py --comparar
```

El comando anterior realiza dos consultas explícitas, una con el motor anterior a Flet (revisión local `39dcc128`) y otra con el actual, en el mismo entorno y sin la interfaz gráfica. Solicita un criterio autorizado (por defecto uno ficticio); no exporta resultados ni imprime las coincidencias. Para observar el navegador añade `--visible`. El motor histórico conserva sus tiempos de espera originales. Ejecutar solo cuando exista autorización de acceso al portal; no subir logs con nombres, errores o URLs sensibles.

## Correcciones 1.0.2

- La bienvenida de Nómina y los avisos de entrada se verifican por su estado visible, no por el mero éxito del clic. Si no avanzan, se reintenta con separación de 1.5 s y un máximo de cuatro intentos por control y ruta, dentro del presupuesto de carga existente. Se conserva el modo visible/oculto y no se reintenta el envío de nombres por este mecanismo.
- Pruebas de regresión para el primer clic sin efecto y bienvenida persistente; integración sintética opcional mediante `VALIDAR.bat --browser`.

## Correcciones 1.0.1

- Selector Persona/Empresa sin altura forzada y con separación vertical respecto a la conexión y al botón Importar Archivo.
- Nómina APF muestra la fase de ejecución (navegador, portal, formulario, envío y validación). La carga del formulario comparte un presupuesto de 45 s (navegación hasta 20 s por intento dentro de ese presupuesto); el servicio tiene 30 s para completar la respuesta después de iniciar la espera. La apertura del navegador puede intentar hasta tres canales, 15 s por canal. No son garantías de latencia del portal ni del cierre del navegador.
- Primero intenta la ruta directa conocida, después la página inicial oficial y su enlace Nómina APF si es necesario; se reconoce el campo original o un campo único identificado por su nombre accesible. No se cambian certificados, permisos, endpoint GraphQL ni se ingresan criterios en otro dominio.
- Los avisos opcionales de entrada se cierran solo cuando están presentes; ya no se espera 15 s por cada aviso ausente ni se añade la pausa fija después de cada respuesta.
- Si el portal no llega a estar disponible, la fila intentada queda en ERROR y las restantes pendientes; no se repite el arranque fallido por cada nombre. No se confunde un timeout con cero coincidencias.
- El motor conserva el formulario público, los criterios normalizados y la validación de coincidencias. La captura espera a que termine de descargarse la respuesta GraphQL.
- Diagnóstico: si hay demora, anota la fase y la observación de la fila; opcionalmente usa Mostrar navegador (diagnóstico).

## Nómina Transparente APF

La pestaña Nómina APF funciona independientemente de SIGER, incluso durante una consulta de este último. En Flet permite pegar una lista o incorporar los nombres corregidos de SIGER; la importación genérica TXT/CSV/XLSX permanece en la interfaz anterior. El navegador se ejecuta en modo invisible de forma predeterminada; la opción de diagnóstico permite verlo. Se usa el formulario público y se lee su respuesta GraphQL, sin almacenar claves API ni copiar sesiones.

- Los criterios de búsqueda de Nómina se normalizan a mayúsculas, sin diacríticos (incluida Ñ → N y Ü → U) y sin espacios repetidos; se aplica al pegar, importar o reutilizar personas de SIGER. Los resultados devueltos conservan su escritura original. SIGER no cambia.
- Verde: una o más coincidencias; se indica el total. Seleccionar una fila y pulsar Ver coincidencias (doble clic en la interfaz anterior) abre todas las filas con nombre, institución, puesto y remuneraciones.
- SIN RESULTADOS: respuesta válida con cero coincidencias. ERROR: consulta no verificada; no equivale a ausencia de registros.
- Detener: finaliza la consulta en curso y conserva los resultados parciales.
- Exportar Excel: una fila por coincidencia y una fila por consulta sin coincidencias/error/pendiente. Se puede incluir la hoja SIGER. La fecha de consulta no es el periodo de nómina, que aún no está disponible en el extractor.
- Una coincidencia de nombre no confirma identidad. El módulo PNT solo muestra que está en implementación.
- No subir archivos de resultados, credenciales ni expedientes al repositorio público.

### Instalación para desarrolladores Windows

Con Git, Python 3.11+ y Chrome o Edge instalados, ejecutar en PowerShell de VS Code desde la carpeta donde se guardará el proyecto:

```powershell
git clone https://github.com/JoMagistelo/siger-consultas.git
Set-Location siger-consultas
py -3 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe app.py
```

No es necesario descargar Chromium si Chrome/Edge ya está instalado. Para probar una rama antes de fusionarla, clonar con `--branch NOMBRE_DE_RAMA`. No es necesario activar el entorno ni cambiar la política de ejecución.


## Diagnóstico experimental del transporte RPC

La búsqueda histórica ya utilizaba una petición AJAX POST del formulario público mediante `JS_CONSULTA`, pero solo aprovechaba el total anunciado por el XML. Antes de sustituir toda la navegación de fichas hay que verificar cuántas filas se transmiten realmente, si la selección de una ficha requiere estado de vista y si la paginación es del servidor.

Con la aplicación cerrada, ejecutar `DIAGNOSTICAR_RPC_RED.bat`. Se abre un navegador temporal independiente. Iniciar sesión y entrar en Consulta pública manualmente. Seguir las instrucciones: búsqueda autorizada, cambio de página de empresas, selección de ficha pública, apertura de socios y cambio a la segunda página. Al completar cada acción, pulsar Enter en PowerShell. Se puede finalizar con Q después de la segunda página de socios, o completar el cierre y regreso.

El informe `%LOCALAPPDATA%\SIGERConsultas\Diagnostico\rpc_transporte.json` registra conteos, tiempos, operaciones conocidas y totales de tablas visibles. No guarda nombres, RFC, cuerpos XML, cookies, credenciales ni valores ViewState. No se reproduce tráfico ni se automatizan acciones durante este diagnóstico. Revisar el informe antes de compartirlo.

Como prueba independiente, `DIAGNOSTICAR_RPC_RED.bat --directo` permite introducir un criterio autorizado localmente y ejecutar exclusivamente la petición AJAX original, sin rellenar ni pulsar el formulario. La salida distingue total anunciado de filas detectadas en el XML. Guarda sus métricas en `rpc_transporte_directo.json`, sin sobrescribir el primer informe. No se afirma que los datos estén completos si el XML solo contiene la primera página.

El motor experimental también aprovecha directamente una respuesta ordinaria de apertura pública de socios cuando contiene todas las filas anunciadas y estas coinciden con la primera página visible de la misma ficha. Si no se puede comprobar la integridad, se conserva la extracción paginada existente. No cambia parámetros ocultos, no inventa endpoints ni permite acceder a fichas restringidas. No se ha verificado todavía el comportamiento real del servidor autenticado; por ello no se garantiza reducción del tiempo. Las evidencias se siguen capturando por el procedimiento anterior.

`VALIDAR.bat` incluye las pruebas sintéticas de XML completo/paginado, coincidencia de vista, origen, errores de sesión y privacidad del diagnóstico.


## Transporte híbrido RPC (1.3.0 experimental)

El diagnóstico real mostró que la búsqueda inicial anunció 57 empresas pero devolvió diez; la segunda página de socios se solicitó con desplazamiento 10 y tamaño 10. Por tanto, no se presupone que el servicio entregue la lista completa en una respuesta. La búsqueda observada tardó 27.527 s; el cambio de página de socios observado, 155 ms. Son mediciones individuales, no garantías de rendimiento.

- Cuando el control público declara una configuración PrimeFaces compatible, la búsqueda usa su llamada AJAX nativa sin clic físico. El portal conserva el ViewState y renderiza la tabla para las evidencias. Si la configuración no es compatible, conserva el botón ordinario.
- Para paginar, se usa el paginador nativo del widget público, conservando el tamaño vigente y avanzando una página. Se correlaciona la respuesta con la tabla, desplazamiento, tamaño y frame. No se solicitan tamaños no ofrecidos.
- Los socios se leen directamente del XML cuando el esquema, total, página y primera fila coinciden con la vista pública. Si no se reconoce el fragmento, se lee la misma página renderizada sin enviar otra solicitud. Cuando no existe un widget compatible, se usa la navegación anterior. Si una petición ya se despachó y falla, no se reenvía automáticamente.
- Se conservan la primera página, estados parciales y actualización progresiva, con menos refrescos de Flet. Se intenta evitar repetir búsquedas al regresar de una ficha cuando se limpia el formulario pero la tabla coincide con la lista en memoria y el retorno propio fue confirmado.
- En Ver socios se muestran páginas XML, páginas AJAX/DOM, páginas DOM y segundos. Las restringidas se distinguen en negritas y ocre. La navegación de apertura/cierre de ficha, selección de empresa y evidencias todavía usa el portal cuando es necesario; no se ha implementado un cliente HTTP independiente. No se cambia el acceso por pago, ni se crea una base de datos.

Prueba: ejecutar VALIDAR.bat y después INICIAR.bat. Consultar el mismo criterio de 57 resultados con Todas las fichas públicas. Verificar el total de socios de una ficha de 262 registros, sus métricas y que las empresas restringidas sigan marcadas correctamente. Si las páginas XML son cero, el camino optimizado no estuvo disponible en esa sesión. Comparar el tiempo total y los mensajes de restauración de búsqueda. Probar también cero resultados y una consulta pequeña. No fusionar antes de confirmar en el portal real.


## Llenar cédula (1.4.0)

La aplicación conserva los colores y controles originales. **Llenar cédula**
contiene **Llenar formato** y **Metadatos**. En **Rastrear empresas** siguen los
módulos Registro Público de Comercio, Nómina APF y PNT.

1. Carga la evaluación socioeconómica CSE (.xlsm o .xlsx compatible) y tu
   plantilla de Cédula v1.0 (.xlsx). No se incluye ningún expediente o
   plantilla con datos en el repositorio.
2. Revisa los metadatos y las cuatro tablas mapeadas; ambas vistas tienen
   datos personales horizontales, directorio público y un selector de sección
   que muestra una tabla a la vez. En Metadatos, hijos, padres, hermanos y
   dependientes se reúnen en Estructura familiar, con la dependencia declarada
   marcada, desmarcada o no declarada. Activos y pasivos financieros se muestran
   juntos con su naturaleza diferenciada. La extracción y el mapeo al Excel
   conservan los registros originales. No se ejecuta VBA: se leen las celdas
   combinadas, las enlazadas a los controles de formulario y su catálogo
   Combos. Los renglones ocultos de la evaluación CSE con datos se señalan
   para revisión, no se incorporan automáticamente.
3. Al cargar la evaluación se consulta la fotografía del directorio público
   (solo se envían los tres campos de nombre de la persona evaluada). Una
   coincidencia nominal exacta y única con fotografía disponible preselecciona
   su inclusión y la del puesto propuesto (sin sustituir el declarado).
   La coincidencia no acredita identidad; verifica la foto y desmarca la
   inclusión si no corresponde. Si se desmarca, se exporta sin imagen ni
   puesto derivado del directorio. No se consultan fotografías de familiares
   o referencias. Se elimina la imagen de ejemplo y se usa un tamaño físico
   fijo que evita deformarla.
4. Opcionalmente pulsa **Consultar cargos en Nómina APF** para consultar los
   nombres de Vínculos (un solo envío por nombre normalizado; se omiten
   menores declarados y nombres no utilizables). Sólo se envían nombres, no
   relaciones, teléfonos, edades ni expedientes. Revisa los candidatos exactos:
   los únicos se preseleccionan y los múltiples requieren elección explícita.
   **Aplicar cargos seleccionados** rellena Institución actual y Puesto actual
   y añade la fuente y fecha de consulta. No se incorporan remuneraciones ni
   se afirma vigencia laboral o identidad únicamente por una coincidencia
   nominal. Las filas no confirmadas quedan sin cargo.
5. Descarga una copia en Excel. Se conservan las demás hojas y secciones;
   si hay datos preexistentes en tablas no solicitadas, se pide confirmación.
   Los datos no declarados quedan en blanco; no se derivan RFC, CURP ni otros
   identificadores a partir del nombre o nombre de archivo. Se hacen visibles
   las filas de la hoja que contienen registros mapeados y se limpian filtros
   de las tablas objetivo; las filas vacías no se desocultan. Los importes
   se muestran con formato contable y conservan su valor numérico; Tipo de
   cuenta usa directamente el tipo declarado y Observacion sólo los datos
   adicionales existentes.

La compatibilidad se valida con las hojas y encabezados de la versión CSE
revisada y las tablas nombradas de Cédula v1.0; no es un lector de cualquier
Excel. La información permanece en memoria salvo la copia que decides guardar.
La situación jurídica se muestra únicamente como información declarada, no
como clasificación ni decisión.

RPC: las búsquedas con 10 o más resultados guardan solo el conteo. En el
modal de coincidencias puedes recuperar el listado y luego una ficha
individual o todas las pendientes, explícitamente. Las consultas con menos
de diez coincidencias se recuperan automáticamente con el modo predeterminado.

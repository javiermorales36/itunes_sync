# Manual de iTunes y Rockbox

Guía de uso del sincronizador y del gestor de podcasts para el Surfans con
Rockbox.

## 1. Qué hace la aplicación

- **Panel de sincronización (`panel_sync.py`)**: organiza el contenido en las
  pestañas Música y Podcasts y copia la selección desde iTunes al destino.
- **Gestor de podcasts (`marcar_escuchados.py`)**: lee el estado de
  reproducción de iTunes, importa los episodios reproducidos de Rockbox y
  permite marcar episodios manualmente en iTunes.
- **Sincronizador de consola (`sync_itunes_to_wolfang.py`)**: ofrece las mismas
  funciones principales mediante argumentos de línea de comandos.

El panel puede copiar audio al Surfans y a destinos móviles detectados. Las
operaciones de borrado descritas aquí se limitan a Podcasts del Surfans; no
borran archivos del móvil.

## 2. Iniciar el panel

Abre PowerShell en la carpeta del proyecto y ejecuta:

```powershell
python .\panel_sync.py
```

Para abrir directamente el gestor de episodios:

```powershell
python .\marcar_escuchados.py
```

El gestor necesita iTunes instalado y accesible mediante COM en Windows.

## 3. Sincronizar música y podcasts

1. Conecta el Surfans por USB.
2. En **Reproductor**, pulsa **Buscar reproductor** y selecciona la unidad
   marcada como Rockbox.
3. Comprueba la ruta del XML de iTunes. Si no es correcta, pulsa **Examinar**.
4. Selecciona contenido por separado en las pestañas **Música** y **Podcasts**.
   Puedes buscar, seleccionar los elementos visibles o limpiar la selección.
5. Si quieres incluir audio de otra carpeta, elígela en **Carpeta adicional** y
   pulsa **Añadir / quitar**. Estas carpetas se muestran como música.
6. Usa **Vista previa** para revisar el registro sin copiar archivos.
7. Cuando la selección sea correcta, pulsa **Sincronizar ahora**.

En el Surfans de este equipo, la música se guarda en `E:\musica` y los podcasts
en `E:\Podcasts`, si esas carpetas existen. El programa intenta reutilizar las
carpetas existentes; si no existen, usa `MUSIC` y `PODCAST`.

La opción **Generar listas .m3u8** guarda listas de reproducción para Rockbox.
Déjala desactivada si no las necesitas.

### Auto-sincronización de podcasts

**Auto-sincronizar podcasts** copia los episodios que iTunes considera
pendientes. Si el destino es Rockbox, puede ofrecer limpiar de Podcasts los
episodios que iTunes marca como reproducidos. Confirma la operación y revisa el
registro. Si el destino es un móvil, la aplicación copia los pendientes, pero
no borra episodios del móvil.

## 4. Registrar escuchas de Rockbox en iTunes

### Preparar Rockbox

Rockbox solo puede exportar las reproducciones que haya registrado en su base
de datos. Para prepararla:

1. Activa **Settings → General Settings → Database → Gather Runtime Data**.
2. Comprueba que los podcasts aparecen en **Database**. Si faltan, ejecuta
   **Database → Update Now**; si hace falta una inicialización completa, usa
   **Initialize Now** y espera a que termine.
3. Reproduce el episodio desde Rockbox después de activar la recopilación.
4. Ejecuta **Database → Export Modifications**.

Rockbox crea el archivo:

```text
\.rockbox\database_changelog.txt
```

La exportación no se crea automáticamente al escuchar. Las reproducciones
anteriores a activar **Gather Runtime Data** no se pueden reconstruir.

### Cargar y marcar episodios

1. Conecta el Surfans al PC para que Windows pueda leer la unidad.
2. Abre **Episodios escuchados...** desde el panel principal.
3. Pulsa **Cargar reproducidos de Rockbox**.
4. Revisa los episodios que quedan seleccionados. El panel solo selecciona
   coincidencias con episodios de iTunes y no los marca automáticamente.
5. Pulsa **Marcar como escuchados** para actualizar iTunes.

El estado de iTunes se basa en `PlayedCount`: un contador mayor que cero aparece
como reproducido. El filtro **Todos / Reproducidos / Pendientes** permite revisar
el estado. **Desmarcar** restablece el contador a cero.

Si no hay coincidencias, comprueba que el episodio esté en la base de datos de
Rockbox y en la biblioteca de iTunes, y que programa y título coincidan.
Coincidencias ambiguas se omiten para evitar marcar el episodio equivocado.

## 5. Borrar podcasts reproducidos del Surfans

Hay dos flujos:

### Después de cargar desde Rockbox

Marca la opción **Tras marcar, borrar podcasts del Surfans** y pulsa
**Marcar como escuchados**. La confirmación ofrece:

- **Sí**: marca en iTunes y borra del Surfans las copias de los episodios que se
  marcaron correctamente.
- **No**: marca en iTunes, sin borrar archivos.
- **Cancelar**: no realiza ninguna acción.

Cuando el historial de Rockbox contiene la ruta del archivo, se usa esa ruta
exacta. En otros casos, el panel solo borra coincidencias inequívocas de
programa y título. Si hay duda, conserva el archivo y lo indica en el registro.

### Si se marcaron en iTunes desde otro dispositivo

Si escuchaste el episodio en el móvil y ya sincronizaste su estado con iTunes,
abre el gestor y pulsa **Borrar del Surfans lo reproducido en iTunes**. El panel
busca episodios reproducidos en iTunes y elimina las copias coincidentes solo
de la carpeta Podcasts del Surfans.

En ambos flujos:

- No se borra música.
- No se borran archivos del móvil.
- No se elimina el episodio de la biblioteca de iTunes.
- Si el nombre o programa no coincide con la copia del Surfans, el archivo se
  conserva; revisa **Actividad** para ver el resultado.

## 6. Leer el registro y resolver problemas

- **No aparece el reproductor**: conecta el Surfans y pulsa **Buscar
  reproductor**. La unidad debe contener la carpeta `.rockbox`.
- **No se encuentra el XML de iTunes**: usa **Examinar...** y selecciona
  `iTunes Music Library.xml`.
- **No aparece el historial Rockbox**: activa **Gather Runtime Data**, comprueba
  que el podcast está en Database y ejecuta **Export Modifications**. La
  aplicación espera `\.rockbox\database_changelog.txt`.
- **La exportación de Rockbox falla**: espera a que termine la actualización de
  Database y confirma que el episodio aparece en Database antes de volver a
  exportar.
- **La limpieza tarda**: el panel consulta los episodios de iTunes y recorre
  Podcasts en el Surfans. Mira el estado y el registro; **Listo** significa que
  terminó. Si informa cero borrados, no encontró copias coincidentes.
- **El episodio no se borra**: revisa programa y título, y confirma que el
  archivo sigue dentro de `Podcasts` en el Surfans. Los nombres truncados se
  comparan solo cuando el prefijo identifica un único episodio.

## 7. Uso desde consola (opcional)

Vista previa de una lista de iTunes:

```powershell
python .\sync_itunes_to_wolfang.py --player E:\ --playlist "Nombre" --dry-run
```

Sincronización de una lista y creación de archivos `.m3u8`:

```powershell
python .\sync_itunes_to_wolfang.py --player E:\ --playlist "Nombre" --m3u
```

La opción `--dry-run` muestra lo que se copiaría sin copiar archivos.

## 8. Instalador de Rockbox

`instalar_rockbox_f20.py` es un asistente específico para Surfans F20 HW4.
Incluye instrucciones para respaldar y formatear la tarjeta. Si Rockbox ya está
instalado y el reproductor funciona, no ejecutes ese instalador para la
sincronización diaria.

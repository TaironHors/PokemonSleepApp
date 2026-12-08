# Pokémon Sleep · Inventario local

La app guarda el inventario en esta computadora, distingue variantes por separado y puede importar `MiEquipo` y `BaseData` desde el archivo XLSX existente. Al importar, solo añade a `MiEquipo` las filas con datos de un ejemplar real; las filas que solo contienen información base de especies no se confunden con Pokémon tuyos.

## Abrir la app en Windows

1. Abre la carpeta `PokemonSleepApp` en el Explorador de archivos.
2. Haz doble clic en `run.bat`. La primera vez puede tardar unos minutos mientras prepara la app.
3. Deja abierta la ventana negra que aparece; es la que mantiene la app funcionando.
4. Abre tu navegador y escribe <http://127.0.0.1:5000> en la barra de direcciones.
5. Si quieres cerrar la app, cierra la ventana negra. Para volver a abrirla, repite el paso 2.

## Instalar como programa de Windows

1. En el ordenador donde está el proyecto, haz doble clic en `build_windows.bat` y espera a que termine.
2. Si Inno Setup está instalado, puedes usar `dist\PokemonSleep-Setup.exe`: ejecútalo y sigue el asistente. No hace falta instalar Python.
3. Si no está instalado Inno Setup, usa `dist\PokemonSleep-Windows.zip`: extrae todo, abre la carpeta y ejecuta `install.bat`.
4. Abre **Pokémon Sleep** desde el menú Inicio. Se abrirá en el navegador; deja abierta la ventana negra mientras la uses y ciérrala al terminar.

El proyecto incluye [PokemonSleep.iss](./PokemonSleep.iss) para crear el instalador y el workflow de [Windows release](./.github/workflows/release.yml), que ejecuta las pruebas y genera el `Setup.exe` y el ZIP al publicar una etiqueta `v*`. La autorización recibida permite distribuir públicamente las imágenes incluidas en el repositorio y en sus releases.

En instalaciones nuevas, la aplicación se instala en `%LOCALAPPDATA%\Programs\Pokemon Sleep`; los accesos **Pokémon Sleep** y **Desinstalar Pokémon Sleep** se añaden al menú Inicio. Ejecutar un instalador más reciente sobre la misma instalación la actualiza. La desinstalación elimina los archivos del programa, pero conserva la base de datos de `%LOCALAPPDATA%\PokemonSleepApp\inventory.sqlite3` para que no pierdas el inventario. La base de datos está separada de los archivos del programa para que una actualización no borre tus datos. El paquete no incluye la base de datos del ordenador donde se compiló: importa tu Excel desde la app instalada para trasladar el inventario. Las imágenes descargadas se conservan al actualizar el programa.

## Preparar el inventario

1. En la página principal, pulsa **Importar Excel** y elige `Pokemon_Sleep_Analisis.xlsx`.
2. Pulsa **Actualizar catálogo y variantes** y espera el mensaje de confirmación. Este paso necesita conexión a internet y descarga también las imágenes al PC.
3. Pulsa **Añadir Pokémon** y empieza a escribir el nombre en el campo de búsqueda; por ejemplo, `Pik` muestra Pikachu y sus variantes. Elige la sugerencia correcta.
4. Completa el nivel, la naturaleza y las subhabilidades que tiene tu ejemplar. Los espacios se desbloquean en los niveles **10, 25, 50, 70 y 80**; gris significa común, azul rara y dorado muy rara. Marca **Este Pokémon es shiny** o **favorito** si corresponde; la imagen shiny se descarga automáticamente la primera vez que se marca y queda guardada en este equipo.
5. El primer ingrediente se completa automáticamente cuando Pokéxperto lo conoce. Confirma los ingredientes de Nv. 30 y 60 y corrígelos si no coinciden con tu ejemplar.
6. Elige cómo obtuviste el Pokémon: capturado ya en esa forma o evolucionado. Para especies sin preevolución, la opción de captura ya aparece seleccionada. Registra la frecuencia que ves en el juego usando horas, minutos y segundos; esa lectura observada se guarda aparte de la estimación.
7. En el inventario, pulsa **Evolucionar** para cambiar la forma del mismo registro. La app conserva los ingredientes y los datos personales, actualiza los datos base y borra la frecuencia observada anterior para que no quede desactualizada.
8. Si antes veías una variante repetida, pulsa **Actualizar catálogo y variantes** una vez; también se corrigen las formas antiguas al abrir de nuevo la app.
9. En la página principal, usa **Descargar copia de seguridad** para guardar el inventario, el catálogo, las recetas, su progreso, las cantidades de ingredientes y el calendario de eventos en un archivo SQLite. **Restaurar copia** reemplaza los datos actuales por los de ese archivo; confirma que quieres hacerlo antes de continuar. Las imágenes locales no se incluyen.

Al ejecutar `run.bat`, el inventario se guarda en `data/inventory.sqlite3` dentro de esta carpeta. En la versión instalada se guarda en `%LOCALAPPDATA%\PokemonSleepApp\inventory.sqlite3`. En ambos casos los datos del inventario no se envían a internet; al actualizar el catálogo, consultar una ficha o sincronizar el calendario, la app solo solicita información pública a Pokéxperto.

Al añadir un Pokémon también puedes elegir **Rellenar con dos capturas**. Selecciona la parte superior y la inferior de su ficha y pulsa **Leer capturas y rellenar**. El reconocimiento en español se ejecuta en el navegador de este ordenador con el lector y el modelo incluidos en la app; las imágenes no se guardan ni se envían a internet. Además del nivel, naturaleza, sexo, frecuencia y subhabilidades, intenta leer el PA, la capacidad, bayas e ingredientes por ayuda, caramelos, EXP pendiente, fecha y lugar de encuentro, sueño compartido y efecto de la habilidad principal. Los iconos y algunos textos pueden no reconocerse, así que revisa todo antes de guardar. El formulario manual sigue disponible y permite consultar o corregir esos datos.

Las filas antiguas del Excel que solo tenían el nombre, la baya y la especialidad de una especie se ocultan del inventario y de los equipos sugeridos. No se borran de la base de datos. Al volver a importar, esas filas vacías ya no se añaden.

## Recetas e ingredientes

1. Abre la app y pulsa **Recetas e ingredientes**.
2. El catálogo inicial ya viene incluido: puedes consultarlo sin conexión.
3. En **Mis ingredientes**, escribe cuántas unidades tienes y pulsa **Guardar cantidades**. Deja una casilla vacía si no sabes la cantidad; escribe `0` si no te queda ese ingrediente.
4. En la lista de recetas puedes filtrar por curris, ensaladas o postres, y por recetas descubiertas, pendientes o que puedes cocinar con lo que tienes.
5. Marca **Ya descubrí esta receta**, introduce su nivel actual (1–70) y pulsa **Guardar** para registrar tu progreso.
6. Pulsa **Generar equipo para esta receta** para ver hasta cinco Pokémon de tu inventario que mejor cubren los ingredientes que necesitas. El objetivo inicial son 21 comidas (3 comidas al día por 7 días); puedes cambiarlo si solo quieres preparar algunas.
7. **Actualizar recetas** consulta Pokéxperto por internet y descarga imágenes que falten. El progreso de recetas y tus cantidades se conservan al actualizar.

El catálogo está basado en la [página de platos de Pokéxperto](https://www.pokexperto.net/index2.php?seccion=pokemonsleep/platos). El catálogo y las imágenes de recetas vienen incluidos en `static\images\recipes`; las imágenes de ingredientes existentes también se reutilizan.

La sugerencia de equipo prioriza ingredientes que te faltan, ingredientes desbloqueados según el nivel, especialidad, naturaleza, subhabilidades y frecuencia estimada. Es una guía de cobertura, no predice cantidades exactas ni activaciones aleatorias; confirma que Snorlax pide curris, ensaladas o postres de esa categoría durante la semana.

## Equipo para fragmentos de sueño

En la página principal, pulsa **Equipo de fragmentos**. La app recomienda hasta cinco Pokémon de tu inventario, priorizando la habilidad principal de fragmentos y su nivel, la subhabilidad **Bonus Fragmentos de Sueño**, las activaciones y la velocidad de ayuda. Como las habilidades se activan al azar, la sugerencia compara el potencial registrado y no puede garantizar una cantidad concreta de fragmentos. Los efectos se contrastan con la [guía de habilidades principales de Pokéxperto](https://www.pokexperto.net/index2.php?seccion=pokemonsleep/habilidades).

## Equipo para subir el rango de Snorlax

En la página principal, pulsa **Equipo para Snorlax**. Elige una de las siete islas normales, indica el bonus de zona que ves en el juego y selecciona el rango que quieres alcanzar. En Isla Verdegal debes marcar también las tres bayas favoritas de esa semana; las demás islas muestran sus bayas fijas. Indica también si Snorlax pide curris, ensaladas, postres o cualquier categoría, cuántas comidas esperas preparar y la capacidad del puchero. El calendario se actualiza automáticamente al abrir esta página si lleva más de 24 horas sin sincronizarse; también puedes pulsar **Actualizar calendario de eventos** para forzarlo. Las fechas guardadas se usan sin conexión y la Comilona copiosa se selecciona automáticamente dentro de sus fechas. Si otro evento modifica la cocina, introduce sus bonus en **Otro evento**.

La app muestra el equipo de bayas de tu inventario y, debajo en un recuadro sombreado, una referencia teórica calculada con todas las especies y variantes de la base de datos. Para esa comparación se suponen Nv. 60, 100% de energía y naturaleza neutral; no cuenta subhabilidades, cintas, cocina ni efectos/activaciones de habilidades. Optimiza únicamente el aporte de bayas y no es una garantía ni una simulación completa del juego.

También busca recetas que quepan en el puchero y estima el aporte semanal de los platos usando el nivel registrado de cada receta. Puedes guardar los niveles desde **Recetas e ingredientes**. En el recuadro sombreado, cada Pokémon teórico muestra sus ingredientes posibles y la receta de mayor aporte compatible con esos ingredientes, la categoría, el puchero y el evento. La receta se considera aunque aún no esté descubierta (se calcula a Nv. 1 si no tiene nivel registrado). Los ingredientes indican tipos disponibles en el catálogo, no cantidades producidas, así que el total combinado solo es una posibilidad si se consigue reunir el stock necesario. Durante las fechas, la Comilona copiosa añade 30 ingredientes al puchero y multiplica por 1,5 el Poder Zzz de los platos que contienen Frutos Secos de Picoteo ([detalles del evento](https://www.pokexperto.net/index2.php?seccion=pokemonsleep/evento&id=g74)). El calendario almacena fechas y nombres; los bonus de cocina de otros eventos se introducen manualmente para evitar asumir efectos que no estén integrados.

El rango potencial suma la estimación del equipo de bayas y las comidas que indiques, pero no es una garantía: supone que puedes cocinar todas esas comidas, no añade ingredientes extra al puchero ni simula platos riquísimos, activaciones aleatorias, cambios de energía o el efecto de cambiar de equipo para reunir ingredientes. El catálogo de recetas y los multiplicadores de nivel se basan en [Pokéxperto](https://www.pokexperto.net/index2.php?seccion=pokemonsleep/platos); las metas de rango y el poder de las bayas también quedan disponibles sin conexión.

## Imágenes locales

Al actualizar el catálogo, la app descarga automáticamente las imágenes disponibles y las guarda en estas carpetas para usarlas sin conexión. En las siguientes actualizaciones solo descarga archivos que aún no estén guardados. Si quieres añadir o reemplazar una imagen manualmente, puedes copiar un archivo autorizado a la carpeta correspondiente:

- Pokémon normal: `static\images\pokemon\0001-bulbasaur.png` (número de Pokédex, nombre y extensión).
- Variante: `static\images\pokemon\0025-pikachu-capitan.png` (número, nombre, variante y extensión; todo sin acentos y separado por guiones).
- Pokémon shiny: el mismo nombre con `-shiny` antes de la extensión, por ejemplo `0001-bulbasaur-shiny.png`.
- Ingredientes: `static\images\ingredients\miel.png` o `cacao-relajante.png` (nombre del ingrediente sin acentos y con guiones).
- Recetas: `static\images\recipes\curri-de-manzana-selecta.png` (nombre de la receta sin acentos y con guiones).
- Cintas: `static\images\ribbons\ribbon-1.png` hasta `ribbon-4.png`.

Se aceptan PNG, WEBP, JPG o JPEG. Si un archivo no está, la app muestra el nombre sin dejar un cuadro de imagen roto. Las imágenes descargadas de Pokéxperto se distribuyen públicamente con la autorización recibida.

La frecuencia estimada replica la fórmula de la columna I de **MiEquipo**: frecuencia base × `1 - (nivel - 1) × 0,002008`; multiplica además por `0,93` por cada Velocidad Ayuda S y por `0,86` por cada Velocidad Ayuda M desbloqueadas. La naturaleza aplica `0,9` para Huraña, Firme, Pícara y Audaz; `1,075` para Osada, Modesta, Serena y Miedosa; y `1` para las demás. El resultado se redondea al segundo. Por eso Bulbasaur base 4.400, Nv. 19 e Ingenua da **4.241 s (1 h 10 min 41 s)**. La energía y la cinta no se aplican a esta estimación de la hoja; la frecuencia actual observada se guarda por separado.

La fórmula se verificó contra la columna I de tu archivo XLSX y las categorías de subhabilidad contra su hoja **HabilidadesSecundarias**. Es una estimación con esa hoja como fuente de verdad; otros efectos del juego que no estén en la fórmula no se añaden.

## Valoración y protección de la colección

Cada Pokémon recibe una puntuación orientativa de 0 a 100 basada en su especialidad, naturaleza, subhabilidades, ingredientes y capacidad de carga. El nivel no es una medida de calidad; la habilidad principal se explica por separado y no suma puntos. La capacidad aporta un punto por cada cinco espacios, hasta seis, como aproximación al tiempo antes de que se llene el inventario. PA, energía, niveles de habilidad y otros datos actuales se muestran como contexto, no como calidad permanente. Para especialistas en ingredientes se muestra además el patrón AAA, de dos ingredientes o ABC; el pequeño extra por enfoque no pretende medir una producción exacta ni convierte los patrones variados en malos.

La puntuación parte de 50 puntos y suma o resta puntos por las características útiles para el rol (incluida la naturaleza y las subhabilidades relacionadas con la frecuencia de ayuda); se limita al intervalo 0–100. Para ingredientes completos, AAA suma 6 puntos y los perfiles de dos ingredientes o ABC suman 4. Abre **Ver motivos** para revisar cada aporte: verde indica un factor favorable, rojo uno que no ayuda al rol, y amarillo un dato pendiente. La explicación es local, funciona sin conexión y no envía datos personales a una IA o servicio externo.

La app solo muestra «Candidato a enviar al profesor» si hay otro Pokémon de la misma especie y variante, sexo y condición shiny, y el candidato tiene menos de 55 puntos y al menos 12 puntos menos que el mejor del grupo. El aviso no envía ni elimina nada. Si ese Pokémon es el único de su grupo, queda protegido. Usa **Quiero conservarlo** para fijar tu preferencia incluso si es un duplicado.

Al editar un Pokémon, puedes indicar si ya usaste una **Menta Neutra**. Según el [anuncio oficial](https://www.pokemonsleep.net/en/news/323930363034393439313037313133393835/), elimina todos los efectos positivos y negativos de la naturaleza; no la cambia y el efecto no se puede deshacer ([detalle](https://bulbapedia.bulbagarden.net/wiki/Neutralizing_Mint)). La valoración también puede avisar si una subhabilidad S tiene una mejora de categoría posible con una semilla; el juego elige al azar entre las mejoras elegibles, así que no es una promesa de mejora concreta. Consulta las guías de [naturalezas](https://www.pokexperto.net/index2.php?seccion=pokemonsleep/naturalezas) y [habilidades secundarias](https://www.pokexperto.net/index2.php?seccion=pokemonsleep/habilidades_secundarias).

La puntuación es una guía comparativa sencilla, no una calculadora exacta de rendimiento. La app permite registrar recetas descubiertas y su nivel, guardar stock de ingredientes, sugerir equipos para recetas, recomendar equipos para fragmentos de sueño y estimar equipos para Snorlax que consideran bayas, categoría de platos y bonus de cocina configurables. La página pública de noticias oficial consultada no ofrece un calendario estructurado; por eso el botón de actualización usa como respaldo el calendario semanal de Pokéxperto. Las fechas guardadas también se consultan sin conexión.

## Verificaciones

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

GitHub Actions ejecuta estas pruebas en Windows con Python 3.11 y 3.12 al hacer push o abrir una solicitud de cambios.

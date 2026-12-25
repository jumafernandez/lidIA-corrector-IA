# LidIA 🧠

**Devoluciones de entregas con IA** — Laboratorio de Investigación en Ciencia de Datos & Inteligencia Artificial (LICDIA) - UNLu

Lidia es la asistente del equipo docente: cada estudiante le entrega una versión completa de su trabajo y recibe una devolución formativa. La corrección final siempre la revisa y la firma un docente humano.

## El flujo

1. **Versiones preliminares** — cada estudiante tiene un cupo por instancia de evaluación (default **3**). Cada una evalúa una *entrega completa*: no es un chat de avances; presentar algo inmaduro también consume el intento (y esa es parte de la lección).
2. **Preguntas aclaratorias** — sobre cada devolución, hasta **3** preguntas (default). Lidia aclara su devolución pero no evalúa contenido nuevo ni reescribe el trabajo: eso es para la próxima entrega.
3. **Entrega definitiva** — no consume ese cupo ni se vuelve a corregir: es la versión que el estudiante marca, con la devolución que ya leyó. En los exámenes es la única entrega, y su corrección **solo la ven los docentes** hasta que la validan. Un docente la edita/aprueba y recién ahí le llega firmada al estudiante (en la app y por correo si hay SMTP configurado). También puede *reabrir* la entrega para pedir una nueva versión.

## Cursos, instancias de evaluación y tipos

* **Cursos** — el contenedor: docentes asignados y estudiantes inscriptos. Un curso puede tener varios docentes y un estudiante puede estar en varios cursos.
* **Instancias de evaluación** — cada curso tiene las que necesite (TP1, parcial, trabajo final…), cada una con su consigna, su material de corrección y sus cupos. Nacen como *borrador* (invisibles) y se activan cuando están listas. **Las configuran los docentes del curso.**
* **Tipos de instancia**:
  * *Trabajo abierto* — se evalúa contra consigna + rúbrica (sin nota numérica; devolución formativa por criterio).
  * *Examen escrito* — preguntas como ítems, cada una con su respuesta esperada y su **puntaje**. Se entrega una sola vez: la corrección revela cada respuesta correcta y propone una calificación por puntaje.
  * *Multiple choice* — preguntas con opciones y clave por ítem, y **una única oportunidad de entrega**, corregida contra la clave con calificación sugerida y firma docente.
* **Exámenes en papel** 📷 — en escrito y multiple choice, el estudiante puede subir **fotos de su examen resuelto a mano** (hasta 6, JPG/PNG). Un modelo con visión lo transcribe fielmente (sin corregir nada) y el estudiante **revisa la lectura antes de confirmar**: nada se registra ni consume cupo hasta ese momento. La transcripción no se edita — lo que vale es el papel, que el docente conserva para cotejar.
* **Cuenta propia** — cualquier usuario cambia su contraseña desde su nombre en la barra superior. La contraseña inicial generada se muestra en la ficha (docente o estudiante) hasta que la persona la cambia.
* **Bajas con historial protegido** — cursos, docentes y estudiantes se pueden eliminar solo si no tienen entregas (o firmas de corrección) asociadas; si las tienen, el camino es deshabilitar o desactivar. Las instancias, igual.
* Las respuestas esperadas / clave son material interno: el estudiante nunca las ve, y las preguntas aclaratorias tampoco pueden filtrarlas (el estándar no viaja en ese contexto).

## Roles y usuarios

* **Roles** — `admin` (coordinación: ve todo y administra cursos, docentes y configuración), `docente` (administra solo sus cursos: instancias, entregas, estudiantes) y `student`.
* **Estudiantes** — alta individual o masiva (archivo CSV o pegando el listado `DNI, Apellido y Nombre, correo`, directo desde una planilla), siempre dentro de un curso. Si el DNI ya existe, solo se lo inscribe. Habilitar/deshabilitar es un clic: quien está deshabilitado conserva su historial y ve un aviso amable para regularizar lo administrativo (texto editable).

## Correr en 2 minutos (modo demo, sin API key)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
LIDIA_ADMIN_LOGIN=tu-usuario LIDIA_ADMIN_NAME="Apellido, Nombre" python seed.py --demo
uvicorn app.main:app --port 8080 --env-file .env
```

El `seed.py` crea el usuario de coordinación y **genera su contraseña al azar, mostrándola una sola
vez**; con `--demo` agrega además un curso de ejemplo con tres estudiantes de prueba (omitilo en una
instalación real). Abrí http://localhost:8080 y entrá con esas credenciales.

Sin la clave del modelo la app corre en **modo demo**: todo el flujo funciona con devoluciones de ejemplo,
ideal para mostrar la herramienta sin costo.

## Conectar un modelo real

Copiá `.env.example` a `.env` y completá. El nombre del modelo decide el proveedor: los `claude-…` van por la API de Anthropic y todos los demás por una API compatible con la de OpenAI. Pueden convivir dos, uno que corrige y otro que lee las fotos de los exámenes en papel:

```
# corrige, propone la nota y responde las preguntas
LLM_MODEL=claude-opus-5-5
ANTHROPIC_API_KEY=sk-ant-...

# transcribe las fotos de los exámenes en papel
LLM_MODEL_FOTOS=gpt-4.1-mini
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=sk-...
```

`LLM_MODEL_FOTOS` es opcional: sin ella, `LLM_MODEL` hace las dos cosas. Los trabajos que se corrigen mirando sus páginas los ve siempre el modelo que escribe la devolución.

En `.env.example` hay ejemplos para Gemini (capa gratuita), DeepSeek y **Ollama local** (si la universidad prefiere que ningún dato salga a terceros). Ojo: `uvicorn` solo lee el `.env` con `--env-file .env` (en Docker lo inyecta compose).

**Costo estimado** con `gpt-4.1-mini`: una devolución completa ronda los 15–20 k tokens de entrada y ~1,5 k de salida → **~1 centavo de dólar**. Dos cohortes completas (55 estudiantes × 3 preliminares + preguntas + definitiva) difícilmente superen los **US$ 3–5** en total. Con `claude-opus-5-5`, medido con trabajos reales, cada devolución cuesta **~13 centavos** y tarda unos 45 segundos; un trabajo de 20 páginas, unos 20 centavos, y uno de 60, que es el máximo que se lee, unos 40.

## Docker

```bash
cp .env.example .env   # completar
docker compose up -d --build
docker compose exec lidia python seed.py
```

## Despliegue bajo un prefijo (`tu-dominio/entregas`)

La app se sirve bajo un prefijo con la variable `BASE_PATH`, que prefija enlaces, redirecciones y la cookie de
sesión. En desarrollo se deja vacía y todo queda en la raíz.

```
BASE_PATH=/entregas
```

El proxy debe pasar el path **completo** (sin recortar el prefijo):

```nginx
location /entregas/ {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    client_max_body_size 20m;   # las entregas y los exámenes se suben como archivo
    proxy_read_timeout 300s;    # una devolución tarda entre 30 y 90 segundos
}
```

## La tarea periódica

Los avisos al equipo docente, los recordatorios de vencimiento al estudiantado, las devoluciones de examen que esperan al cierre y el cierre automático de cursadas no viven en la aplicación web: los dispara un comando que conviene correr **una vez por hora**.

```bash
python -m app.avisos              # cierra lo que corresponda y manda los avisos que toquen
python -m app.avisos --dry-run --verbose   # dice qué haría, sin tocar ni enviar nada
```

Es idempotente: cada frecuencia es un tope que el propio programa controla, y cada recordatorio sale una sola vez, así que correrlo seguido no multiplica los correos. Conviene empezar siempre por `--dry-run`, que además es la forma de ver qué cursadas se cerrarían antes de que se cierren, y qué día le llegaría un recordatorio a cuántas personas.

Con systemd, un `.service` de tipo `oneshot` y un `.timer` que lo dispare:

```ini
# lidia-avisos.service
[Service]
Type=oneshot
# el mismo usuario del servicio web: escribe en la misma base
User=lidia
WorkingDirectory=/opt/lidia
Environment=DATA_DIR=/opt/lidia/data
# de acá salen SMTP_HOST y compañía, y APP_URL
EnvironmentFile=/opt/lidia/.env
ExecStart=/opt/lidia/.venv/bin/python -m app.avisos
```

```ini
# lidia-avisos.timer
[Timer]
OnCalendar=hourly
# para que no salga todo clavado en el minuto 0
RandomizedDelaySec=300
# si la máquina estuvo apagada, corre al arrancar
Persistent=true
[Install]
WantedBy=timers.target
```

Se instala con `systemctl enable --now lidia-avisos.timer`. `Persistent=true` recupera una corrida perdida solo cuando ya existe una marca anterior: la primera vez no dispara al habilitarlo, espera a la hora siguiente.

## Administración

* **Cursos** — una **materia** tiene varias **cursadas** (2025, 2026, contracursada…). La coordinación las crea y asigna docentes. Cada cursada tiene su **programa** (contenidos, bibliografía, equipo docente): Lidia lo usa como contexto en todas sus instancias, para situar los comentarios en las unidades que se dieron y no reclamar temas que el curso no cubrió. El programa no es criterio de evaluación: el estándar es la consigna y la rúbrica.
* **Instancias de evaluación** — cada cursada tiene las suyas (TP, parcial, propuesta, trabajo final), con su tipo, consigna, rúbrica o respuestas esperadas, cupos y cantidad máxima de integrantes. Las gestionan los docentes de la cursada desde su ficha.
* **Trabajos que desarrollan una propuesta** — en la definición de un trabajo abierto se marca «Se corrige contra una propuesta aprobada» y se elige de qué instancia sale. Lidia toma la definitiva que ya validó el equipo docente, de esa persona o de alguien de su grupo, y nadie la vuelve a subir; si en el grupo hay más de una, dicen cuál desarrollaron. Verifica que el trabajo cumpla como mínimo con lo propuesto y lo cuenta en un apartado propio, sin cambiar el nivel de ningún criterio de la rúbrica. Recibe además la devolución que se le hizo a la propuesta, para que un cambio sugerido ahí no cuente como un desvío. Quien no tenga una aprobada la puede adjuntar al entregar, y el equipo docente ve cuál de los dos casos es.
* **Docentes** — ABM de la coordinación: usuario, contraseña generada, cursos a cargo.
* **Estudiantes** — alta individual, CSV o pegado masivo; ficha con correo, inscripciones y el **perfil de corrección**: orientación de la devolución para esa persona (más técnica, más pedagógica…). Ajusta tono y foco; el estándar de exigencia es el mismo para todo el grupo.
* **Configuración** — lo global: aviso para deshabilitados y si se envía el nombre de pila al modelo.
* **El inicio** — no es un listado más: muestra la cola de devoluciones que esperan firma, los plazos próximos (cuántas personas van por una versión preliminar, cuántas presentaron la definitiva y cuántas no entregaron nada) y solo las cursadas que piden algo (tienen trabajo sin firmar, un plazo abierto que no venció, o están transcurriendo). Las demás se cuentan en una línea y se ven en Cursos, que tiene filtro por año. Con los años las cursadas se acumulan, y una pantalla que las liste todas deja de responder la única pregunta que vino a responder.
* **Entregas** — arriba, por cada instancia, cuántas personas hay en cada situación sobre el total de habilitadas: solo con preliminar, con definitiva, sin entregar y con reentrega pendiente. Cada persona cuenta una sola vez, así que las cuatro suman el total, y en un trabajo grupal cuentan todos los integrantes. Aparte, en rojo, las definitivas por revisar, contadas por entrega. Con una cursada elegida se ven todas sus instancias; con «Todos los cursos», las que siguen abiertas o tienen algo por revisar. Son los mismos números del inicio y del correo al equipo docente.
* **Cierre automático de cursadas** — una cursada se cierra sola cuando venció lo último que tenía fecha (el plazo más tardío de sus instancias o el fin de la cursada), pasaron **7 días** de eso, y no quedó ninguna devolución sin firmar. Sin ninguna de esas dos fechas no se cierra nunca: el sistema no tiene con qué decidir. El margen existe porque las entregas tardías acordadas por fuera llegan justo en esa ventana. Cerrada, la cursada pasa a solo lectura: el estudiantado sigue viendo sus entregas y devoluciones pero no presenta nada nuevo. El cierre actúa **una sola vez por cursada**: si se reabre desde su ficha, no se vuelve a cerrar sola.

## Correo

LidIA manda tres cosas distintas, y las tres dependen de que haya SMTP configurado (ver `.env.example`):

* **La devolución definitiva al estudiante**, cuando el equipo docente la aprueba; si la entrega es grupal, a cada integrante. En un examen con hora de cierre que se valida antes de que cierre, el correo y la nota al campus esperan: salen con la primera corrida de la tarea periódica después del cierre, entre las 7 y las 21. Lo mismo los exámenes con hora de cierre que no llevan revisión docente.
* **Los recordatorios de un vencimiento al estudiante** que todavía no presentó la definitiva. Funcionan como las notificaciones de un calendario: el equipo docente agrega en cada instancia los que quiera («1 semana antes», «3 días antes», «1 día antes») o ninguno, y cada uno sale una sola vez, a las 7 de la mañana de su día. El que se agrega cuando su día ya pasó no sale; el que no pudo salir porque el servidor estaba caído sale la primera mañana en que vuelve a andar. Cada estudiante puede apagar los suyos en «Tu cuenta». Las instancias nuevas traen uno, tres días antes; las que ya existían al actualizar no traen ninguno hasta que alguien lo agregue.
* **El estado de las cursadas al equipo docente**, con la frecuencia que cada persona elige en «Tu cuenta»:

| Opción | Cuándo sale |
|---|---|
| No me escribas | Nunca. Es lo que trae toda cuenta hasta que alguien elige otra cosa. |
| Solo cuando hay novedades | Cuando entra una entrega o cambia algo, entre las 7 y las 21, nunca dos correos en menos de 6 horas. |
| Un resumen por día | Al cierre del día, a partir de las 20. |
| Un resumen por semana | Al cierre del día, una vez por semana. |

Las tres que escriben **se callan cuando no hay nada que contar**: son topes, no citas. El correo es un tablero —cuántas definitivas hay por revisar y, por cada instancia que sigue abierta, cuándo cierra y los mismos números que las tarjetas de «Entregas»—, no la lista de entregas: el detalle está en la aplicación, que es donde además se puede hacer algo con él. Las cursadas que se cerraron solas desde el último aviso se cuentan ahí mismo; si es lo único que pasó, el correo sale igual.

Cada docente ve únicamente sus cursadas; la coordinación, todas. La opción arranca en «No me escribas» a propósito: un sistema que empieza a mandar correo el día que se actualiza no es una mejora, es una sorpresa.

## Créditos y cómo citarlo

Desarrollado en el **LICDIA** (Laboratorio de Investigación en Ciencia de Datos e Inteligencia Artificial) con la participación del **SIED** (Sistema Institucional de Educación a Distancia), Universidad Nacional de Luján.

El sistema es desarrollo de Juan Manuel Fernández (LICDIA, UNLu). Su implementación en la Universidad Nacional de Luján se lleva adelante junto con los equipos del LICDIA y del SIED, coautores además del resumen que se cita abajo.

Si lo instala en su institución, lo adapta o lo menciona en una publicación:

> Fernández, J. M.; Petrocelli, D.; Tamasi, F.; Marchetti, S.; Ormella, D.; Dellepiane, P.; Ficcardi, M. (2026). *LidIA: retroalimentación formativa asistida por inteligencia artificial con revisión docente*. Jornadas de Ciencia, Tecnología y Extensión, Departamento de Ciencias Básicas, Universidad Nacional de Luján.

`CITATION.cff` trae esos datos en formato legible por máquina: GitHub muestra el botón «Cite this repository» y los gestores bibliográficos lo importan sin retipearlo.

Al desplegar una copia, se pide conservar la mención a LICDIA-UNLu del pie de la interfaz.

Licencia **Apache-2.0** (`LICENSE`): se puede usar, modificar y desplegar, incluso con fines comerciales, conservando el aviso de atribución del archivo `NOTICE` y dejando constancia de los cambios introducidos.

## Investigación

LidIA registra, mientras se usa, lo que después no se puede reconstruir: la configuración exacta con la que se generó cada devolución, el costo y la latencia del modelo, **cuánto reescribió el equipo docente la propuesta de la IA antes de firmarla**, si el estudiantado la leyó y si le sirvió.

El estudiantado decide en «Tu cuenta» si sus entregas pueden usarse; sin ese consentimiento explícito quedan fuera de toda exportación, y usa el sistema exactamente igual. Lo exportado va seudonimizado: cada persona aparece con un código estable por instalación que no permite volver a ella.

## Pendiente (ideas en agenda)

* **Foto del examen en papel**: que el estudiante suba una foto de su examen manuscrito y un modelo con visión lo transcriba para corregirlo contra el estándar — pensado para los cursos de grado (Sistemas Inteligentes, IA, ML), donde el parcial se hace con hoja y lapicera y LidIA los hace parte de una experiencia real de IA.

## Datos personales

* El **DNI nunca se envía al modelo**: es solo identificador de acceso local.
* Al modelo van: el texto del trabajo, el nombre de pila (desactivable en Configuración para anonimizar por completo) y el perfil de corrección.
* Con dos proveedores, las fotos de un examen van solo al que las lee; al que corrige le llega la transcripción.
* Con un proveedor externo, el texto del trabajo sale de la universidad; si eso es un problema, la app funciona igual apuntando `LLM_BASE_URL` a un modelo alojado por la propia institución (Ollama u otro endpoint compatible).

## Antes de producción

Este es un prototipo pensado para demo interna. Para producción: cambiar la contraseña de coordinación y `SESSION`-cookies detrás de HTTPS; quitar la columna `initial_password` (existe solo para repartir credenciales la primera vez); agregar CSRF tokens y rate-limiting; respaldar `data/lidia.db`; y mover la generación de devoluciones a una cola si el curso crece (hoy cada una se procesa durante el request, hasta un minuto, y se corrigen hasta 30 a la vez).

---

*La devolución de Lidia es orientativa: la calificación final la define un docente humano 🧑‍🏫*

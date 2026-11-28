# Sitio web para dentistas — auto-agendado de citas

Sitio sencillo en Flask + SQLite: página de la clínica, formulario para que los
pacientes se agenden solos, y un panel para que el dentista vea/cancele citas.

## Requisitos

- Python 3.10+

La primera vez en una computadora nueva, crea el entorno virtual e instala
las dependencias:

```powershell
cd clinica-dental
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Cómo correrlo

```powershell
cd clinica-dental
.\venv\Scripts\Activate.ps1
python app.py
```

Abre http://127.0.0.1:5000 en el navegador.

- Página principal: `/`
- Agendar cita: `/agendar`
- Panel de cada doctora: `/admin`

`python app.py` usa el servidor `waitress` (apto para uso real) y es
accesible desde otros dispositivos de la misma red (ej. el iPad del
consultorio, en `http://<ip-de-esta-computadora>:5000`). Para desarrollar
con recarga y mensajes de error detallados, pon `FLASK_DEBUG=1` en `.env`:
en ese modo el sitio solo se abre desde esta computadora, porque el
depurador de Flask permite ejecutar código desde el navegador.

La base de datos SQLite se crea sola la primera vez que corres la app (ver
"Dónde se guardan los datos"). Antes de poder agendar citas necesitas crear
al menos una cuenta de doctora — ver la siguiente sección.

## Dónde se guardan los datos (y respaldos)

Por defecto todo vive en la carpeta `data/` del proyecto: `clinic.db`
(doctoras, pacientes, citas, historias clínicas), `uploads/` (PDFs subidos),
`secret_key` y `backups/`. Se puede mover con `DATA_DIR` en `.env`.

**No la dejes dentro de OneDrive, Dropbox o similares**: SQLite se puede
corromper si la carpeta se sincroniza mientras la app está escribiendo. En
Windows se recomienda:

```
DATA_DIR=%LOCALAPPDATA%/ClinicaDental/data
```

Para ver dónde están los datos en esta computadora:

```powershell
python manage.py where
```

**Respaldos automáticos:** mientras la app está encendida, una vez al día
se crea un `.zip` con la base de datos y los PDFs en `DATA_DIR/backups`
(se conservan los últimos 30, configurable con `BACKUP_KEEP`). Para crear uno
al momento: `python manage.py backup`. Conviene apuntar `BACKUP_DIR` a un
disco externo u otra ubicación, para no perderlo todo si falla el disco.

Para **restaurar** un respaldo: detén la app, descomprime el `.zip` y copia
`clinic.db` y `uploads/` a la carpeta de datos.

La clave que firma las sesiones (`SECRET_KEY`) se genera sola, aleatoria, la
primera vez y se guarda en `DATA_DIR/secret_key`; no hace falta configurarla.

## Doctoras / cuentas de acceso

Cada doctora tiene su propia cuenta (correo + contraseña) y su propio panel:
solo ve sus citas, sus horarios de disponibilidad son independientes de los
de las demás, y puede conectar su propio Google Calendar. Los pacientes
eligen con cuál doctora quieren su cita al agendar.

### Que cada doctora cree su propia cuenta (recomendado)

Generas un link de invitación de un solo uso (válido 7 días) y se lo mandas
por WhatsApp o donde prefieras. Ella lo abre y elige su propio correo y
contraseña — nunca te la comparte a ti.

```powershell
cd clinica-dental
.\venv\Scripts\Activate.ps1
python manage.py invite-doctor
```

Esto imprime un link como `http://127.0.0.1:5000/admin/invitacion/<token>`.
Repite el comando una vez por cada doctora (una para tu novia, otra para su
amiga). El link deja de funcionar en cuanto se usa una vez. Si necesitas ver
cuáles invitaciones siguen sin usarse:

```powershell
python manage.py list-invites
```

### Crear la cuenta tú mismo (alternativa)

Si prefieres poner tú la contraseña en vez de que ella la elija:

```powershell
python manage.py add-doctor
```

(la pide de forma oculta en la terminal, no queda escrita en ningún archivo).

Para ver quiénes están registradas:

```powershell
python manage.py list-doctors
```

No hay una pantalla pública de registro sin invitación — solo se crean
cuentas por alguna de las dos formas de arriba.

### Horario y días libres de cada doctora

En el panel, **"Mi perfil" → "Mi horario"**, cada doctora marca qué días
trabaja y de qué hora a qué hora. Mientras no lo guarde, se usa el horario
general de la clínica (`BUSINESS_HOURS` en `config.py`).

En **"Días libres y vacaciones"** puede bloquear una fecha o un rango de
fechas: nadie podrá agendar con ella esos días. Si ya tenía citas en esas
fechas, el panel le avisa cuántas para que las cancele (los pacientes
reciben un correo al cancelarse).

## Personalizar la clínica

Los datos de la clínica (nombre, frase, teléfono, WhatsApp, correo, dirección,
Instagram), los **servicios** (nombre, duración, precio, descripción, orden,
ocultar/mostrar) y el **horario general** se editan desde el panel, en la
página **Clínica**. Cualquiera de las doctoras puede cambiarlos y se ven al
instante en el sitio, en la página para agendar y en los correos.

- La duración de cada servicio es lo que se aparta en la agenda. Cambiarla solo
  afecta a las citas nuevas.
- Un servicio oculto ya no se puede agendar, pero las citas que ya tenía lo
  conservan (y se pueden reagendar).
- Si un servicio tiene precio, se muestra en la página de inicio y al agendar
  ("$500", o "Desde $500" si se marca así).
- El texto del horario en la página de inicio se arma solo a partir del
  horario general. Cada doctora puede tener además su propio horario en
  *Mi perfil*.

Estos datos se guardan en la base de datos (y entran en el respaldo diario). La
primera vez que arranca la app se copian de `CLINIC`, `BUSINESS_HOURS` y
`SERVICES` en [`config.py`](config.py); después de eso, cambiar `config.py` ya
no tiene efecto sobre ellos.

`SLOT_INTERVAL_MINUTES`, `BOOKING_WINDOW_DAYS` y `MIN_LEAD_MINUTES` (en
`config.py`) ajustan cada cuánto se ofrecen horarios, hasta cuántos días a
futuro se puede agendar, y el mínimo de anticipación requerido.

## Correos a los pacientes

La app manda estos correos al paciente:

- **Confirmación** al agendar, con un enlace a su cita.
- **Recordatorio** 24 horas antes (configurable con `REMINDER_HOURS_BEFORE`).
  Si la cita se agenda con menos anticipación, la confirmación cuenta como
  recordatorio. Los recordatorios se mandan mientras la app esté encendida.
- **Cambio de horario** cuando el paciente reagenda.
- **Cancelación** cuando la doctora cancela la cita desde el panel.

Con el enlace de su cita (`/cita/<código>`), el paciente puede ver los
detalles, **cancelar** o **cambiar la fecha y hora** sin llamar a la
clínica, mientras la cita no haya pasado. Si la doctora tiene Google
Calendar conectado, el evento se mueve o se borra automáticamente.

## Configurar el correo

**Cada doctora conecta su propio Gmail** en *Mi perfil → Correo a mis pacientes*.
Los correos de sus citas (confirmación, recordatorio, cambio y cancelación)
salen de su cuenta, con su nombre, y si el paciente contesta le llega a ella.

Para conectarlo necesita una
["contraseña de aplicación"](https://myaccount.google.com/apppasswords) de 16
letras (requiere tener la verificación en 2 pasos activada). La app prueba la
contraseña con Gmail antes de guardarla y la guarda cifrada con la clave
secreta de la app (`DATA_DIR/secret_key`). Si esa clave se pierde o cambia, la
app avisa en *Mi perfil* y la doctora solo tiene que volver a conectarlo.

Mientras una doctora no conecte su correo, sus pacientes no reciben correos
(las citas se guardan igual y el contenido queda en la consola del servidor).
Opcionalmente puedes poner en `.env` una cuenta general de la clínica
(`SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`) que se usa solo para
esas doctoras, con "responder a" la doctora de la cita.

## Conectar Google Calendar

Cuando esto está activado, cada cita que se agenda se crea automáticamente
en el Google Calendar de la doctora correspondiente, con un recordatorio
("popup") configurable — así cada una recibe las notificaciones normales de
Google Calendar en su propio celular (a través de la app de Calendar), sin
necesitar ningún servicio adicional. Si se cancela una cita desde el panel,
el evento también se borra del calendario. Sin esto configurado, el sitio
funciona igual, solo que las citas no aparecen en ningún calendario.

Esto tiene dos partes: **(A)** una configuración técnica que se hace una
sola vez para toda la clínica, y **(B)** cada doctora conecta su propio
calendario desde su perfil, sin volver a tocar Google Cloud.

### A) Configuración única (la haces tú, una sola vez)

1. **Crea un proyecto en Google Cloud**: entra a
   [console.cloud.google.com](https://console.cloud.google.com/), crea un
   proyecto nuevo (o usa uno existente).
2. **Activa la API de Calendar**: en el buscador del proyecto escribe
   "Google Calendar API" y presiona "Habilitar".
3. **Crea una cuenta de servicio**: ve a "APIs y servicios" → "Credenciales"
   → "Crear credenciales" → "Cuenta de servicio". Dale cualquier nombre
   (ej. "clinica-dental-calendar") y termina el asistente sin agregar roles
   adicionales.
4. **Genera la llave**: dentro de la cuenta de servicio que creaste, ve a la
   pestaña "Claves" → "Agregar clave" → "Crear clave nueva" → tipo **JSON**.
   Se descarga un archivo `.json` — guárdalo dentro de la carpeta
   `clinica-dental` (por ejemplo como `service-account.json`). Este archivo
   es sensible, no lo compartas ni lo subas a ningún repositorio público
   (ya está excluido en `.gitignore`).
5. **Configura las variables de entorno**: copia `.env.example` a `.env` si
   no lo has hecho, y llena:
   - `GOOGLE_SERVICE_ACCOUNT_FILE`: la ruta al archivo `.json` (ej.
     `./service-account.json`).
   - `TIMEZONE`: la zona horaria de la clínica (por defecto
     `America/Mexico_City`).
6. Reinicia el servidor (`python app.py`).

### B) Cada doctora conecta su calendario (lo hace cada una, desde el panel)

1. Abre el archivo `.json` de la cuenta de servicio y copia el valor de
   `"client_email"` (algo como
   `clinica-dental-calendar@tu-proyecto.iam.gserviceaccount.com`).
2. En [Google Calendar](https://calendar.google.com/), la doctora va a la
   configuración de su propio calendario → "Compartir con determinadas
   personas" → agrega ese correo con el permiso **"Hacer cambios en los
   eventos"**.
3. En el panel del sitio, entra a **"Mi perfil"** → pon tu propio correo de
   Gmail en "Correo de mi Google Calendar" → Guardar.

Desde ese momento, toda cita que se le agende a esa doctora se crea en su
calendario. El panel muestra un aviso mientras a una doctora le falte este
paso.

## Panel de cada doctora

En `/admin`, cada doctora entra con su propio correo y contraseña (creados
con `manage.py`, ver arriba) y ve únicamente sus próprias citas, con datos de
contacto y notas del paciente, y puede cancelarlas. Desde "Mi perfil" puede
conectar su Google Calendar y cambiar su contraseña.

Cada paciente que se agenda queda registrado automáticamente (identificado
por su correo), compartido entre las doctoras de la clínica — si dos
doctoras atienden al mismo paciente, ambas ven su ficha e historial. Desde
"Pacientes" en el menú del panel, o haciendo clic en el nombre de un
paciente en cualquier cita, se llega a su ficha con:

- Datos de contacto
- Notas clínicas (diagnósticos, tratamientos, observaciones) que el dentista
  va agregando; cada una queda con fecha y hora, formando un historial
- Historial completo de citas (pasadas, próximas y canceladas)
- Historia clínica formal (ver siguiente sección) y documentos subidos

## Historia clínica

Desde la ficha de cada paciente hay dos formas de tener su historia clínica:

**Pacientes nuevos** — botón "Llenar historia clínica". Abre un formulario
con los mismos campos que la plantilla en papel de la doctora (datos
generales, interrogatorio, antecedentes familiares, alergias, reacción a
anestésicos, embarazo) más una tabla de tratamientos donde se agrega una
fila (fecha, diente, diagnóstico, tratamiento) en cada visita. El botón
"Ver / descargar PDF" genera un PDF con el mismo diseño exacto de la
plantilla original, con los datos ya llenados — se puede imprimir o
guardar igual que antes.

**Pacientes de antes de este sitio** — sección "Documentos" en la ficha del
paciente: sube directamente el PDF de su historia clínica ya llenada
(escaneada), sin necesidad de volver a capturar nada. Se puede descargar
después desde ahí mismo.

Nota técnica (solo si algún día cambian el diseño de la plantilla en
papel): el archivo base está en
[`pdf_templates/historia_clinica.pdf`](pdf_templates/historia_clinica.pdf),
y las coordenadas donde se escribe cada dato están en
[`clinical_history_pdf.py`](clinical_history_pdf.py). Si cambia el diseño
del PDF original, esas coordenadas habría que volver a ajustarlas.

## Publicar el sitio en internet

Para que los pacientes puedan agendarse desde fuera de tu red, hay que
desplegarlo en un servidor (por ejemplo Render, Railway o un VPS). La app
ya está lista para eso: `python app.py` usa `waitress`, y todo se configura
con variables de entorno:

- `PORT`: el puerto que indique el servicio (muchos lo ponen solos).
- `DATA_DIR`: una carpeta en un **disco persistente** del servidor (en
  Render/Railway los archivos fuera de un disco persistente se borran en
  cada despliegue, y con ellos la base de datos).
- `SITE_BASE_URL`: la dirección pública, ej. `https://www.tuclinica.com`
  (se usa en los enlaces de los correos y de invitación).
- `SESSION_COOKIE_SECURE=true`: cuando el sitio se sirva por HTTPS.
- `TIMEZONE`: zona horaria de la clínica. Los horarios se calculan en esta
  zona aunque el servidor esté en UTC.
- `SECRET_KEY`: opcional; si no se pone, se genera y guarda en `DATA_DIR`.

Comando de arranque en el servidor: `python app.py`. Los respaldos y
recordatorios corren dentro de ese mismo proceso.

## Estructura del proyecto

```
clinica-dental/
  app.py              # rutas y lógica de la app
  config.py           # datos de la clínica, servicios y horarios
  database.py         # acceso a SQLite
  email_utils.py       # correos de confirmación, recordatorio, cambio y cancelación
  calendar_utils.py    # integración con Google Calendar
  clinical_history_pdf.py  # genera el PDF de historia clínica
  jobs.py              # tareas automáticas: respaldo diario y recordatorios
  backup.py            # respaldos .zip de la base de datos y PDFs
  timeutil.py          # fecha/hora en la zona horaria de la clínica
  pdf_templates/historia_clinica.pdf  # plantilla original escaneada
  manage.py            # cuentas de doctoras, respaldos (uso desde terminal)
  templates/           # páginas HTML (Jinja2)
  static/               # CSS y JS
  data/                 # base de datos, PDFs subidos y respaldos (o DATA_DIR)
  .env.example          # plantilla de variables de entorno
```

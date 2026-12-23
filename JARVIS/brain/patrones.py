"""Los patrones de intencion: lo que el senor puede pedir.

QUE HAY AQUI
------------
Las expresiones regulares que JARVIS usa para entender lo que le piden:
"pon una alarma", "investiga X", "abre Y", "enciende la luz", "hazme una
web"... Cada patron esta seccionado, con su nombre y su comentario.

POR QUE ESTAN AQUI Y NO EN MAIN.PY
-----------------------------------
Estaban en `main.py`, que es el fichero mas grande del proyecto. Y
`chat.py` (el cerebro de la conversacion) las importaba de ahi: 37
expresiones regulares, una por una, dentro de la funcion, en cada mensaje
que llegaba.

O sea: no eran estado, eran constantes. Y las constantes van en su sitio.
"""

from __future__ import annotations

import re

_WAKE_UP_RE = re.compile(
    r"\b(buen[oa]s?\s+d[ií]as|despierta|despertar|wake\s*up|levant(?:a|e)|rutina\b.{0,15}\b(mañana|despertar|buenos d[ií]as)|protocolo\b.{0,15}\b(despertar|despertador|mañana|buenos d[ií]as))\b",
    re.IGNORECASE,
)

_SCREEN_NEW_RE = re.compile(
    r"\b(mira|lleva|leer|qu[eé] dice|ver)\b.*\b(pantalla|esto|screen)\b|"
    r"\b(?:pantalla|screen)\b.*\b(?:mira|dime|qu[eé])\b|\bf1\b|\berror\b",
    re.IGNORECASE,
)

_SCREEN_OFF_RE = re.compile(
    r"\b(?:deja|dejar|para|stop|quita)\s+(?:de\s+)?ver\s+(?:mi\s+)?pantalla\b|"
    r"\b(?:deja|stop|quita)\s+(?:el\s+)?an[aá]lisis\b",
    re.IGNORECASE,
)

_SCREEN_ON_RE = re.compile(
    r"\b(reanud|activ|resume|emps?ieza)\b.*\b(pantalla|an[aá]lisis|ver)\b|\bver\s+mi\s+pantalla\b",
    re.IGNORECASE,
)

_GEST_ON_RE = re.compile(
    r"\b(?:enciende|enci[eé]ndelo|activa|act[ií]valo|prende|arranca|encender|activar|arrancar)\b"
    r"[^.\n]{0,25}\b(?:gestos?|manos?|tracker)\b|"
    r"\bgestos?\b[^.\n]{0,25}\b(?:enciende|encender|activa|activar|prende|arranca|arrancar)\b",
    re.IGNORECASE,
)

_GEST_OFF_RE = re.compile(
    r"\b(?:apaga|ap[aá]galo|desactiva|desact[ií]valo|para|det[ée]n|quita|apagar|desactivar|parar|quitar)\b"
    r"[^.\n]{0,25}\b(?:gestos?|manos?|tracker)\b|"
    r"\bgestos?\b[^.\n]{0,25}\b(?:apaga|apagar|desactiva|desactivar|para|parar|quita|quitar)\b",
    re.IGNORECASE,
)

_CAM_OFF_RE = re.compile(
    r"\b(?:cierra|apaga|para|det[ée]n|quita|deja)\b.*\b(c[áa]mara|webcam|cam)\b|c[áa]mara\b.*\b(?:cierra|apaga|quita|fuera)\b|"
    r"\b(?:ap[aá]gala|ci[eé]rrala|qu[íi]tala|qu[íi]talo|quit[aá]?rla|quit[aá]?rlo|ap[aá]galo)\b|"
    r"\bapaga\s+(?:la\s+)?c[áa]mara\b",
    re.IGNORECASE,
)

_CAM_ON_RE = re.compile(
    r"\b(?:enciende|abre|activa|act[úu]a|prende|muestra|d[eé]jame ver)\b.*\b(c[áa]mara|webcam|cam)\b|c[áa]mara\b",
    re.IGNORECASE,
)

_CAM_ANALYZE_RE = re.compile(
    r"\b(?:analiza|anal[íi]zame|qu[eé] ves|q[uú]e? ves|observa|mira|describe)\b.*\b(c[áa]mara|webcam|cam)\b|c[áa]mara\b.*\b(?:analiza|qu[eé] ves|observa|describe)\b|\b(?:analiza|dime)\b[^.\n]{0,25}\b(?:lo que ves|lo que ve|lo que tienes delante|lo que hay delante)\b",
    re.IGNORECASE,
)

_NEWS_TRIG_RE = re.compile(
    r"\bportada\b|\btitulares?\b|\bqué dice\b|\bqué pone\b|\bqué noticias\b",
    re.IGNORECASE,
)

_NEWS_SITES = [
    "mundo deportivo",
    "el país",
    "marca",
    "as",
    "sport",
    "md",
    "elpais",
    "elmundo",
    "abc",
    "bbc",
    "cnn",
]

_CAMPUS_OPEN_RE = re.compile(
    r"\b(?:abre|abrir|entra|entrar)\b.{0,30}\b(campus|página del ciclo|ciclo|aviesau|aula virtual)\b",
    re.IGNORECASE,
)

_CAMPUS_UNLOCK_RE = re.compile(
    r"\b(desbloque\w*|desbloqu[eé]ala?|quita\s+el\s+bloqueo|entra\s+al\s+campus|abre\s+sesi[óo]n|inicia\s+sesi[óo]n|logue[áa]\w*)\b",
    re.IGNORECASE,
)

_CAMPUS_ASK_RE = re.compile(
    r"\b(esta?\s*(?:abiert[ao]?|desbloquead[ao]?|conectad[ao]?|cargand[ao]?)|"
    r"que\s+(?:tal|paso|ha\s+pasado)|sigue\s+abiert[ao]?|la\s+(?:abriste|abristeis)|"
    r"has\s+(?:abierto|abierto la)|funciona\w*|carga\w*|anda\w*|"
    r"queda\w*|se\s+(?:ha\s+quedado|quedo|cargo)|"
    r"puedo\s+(?:entrar|usar|ver)|me\s+(?:puedes|dejo)\s+entrar)\b",
    re.IGNORECASE,
)

_OPEN_CMD_RE = re.compile(
    r"^\s*(?:jarvis[, ]+)?(?:por favor[, ]+|oye[, ]+)?[¿¡]?\s*"
    r"(?:(?:puedes|podr[ií]as|quiero)\s+abrir|quiero que abras|"
    r"abre|[áa]breme|abrir|inicia|iniciar|lanza|l[áa]nzame|ejecuta|arranca)\s+"
    r"(.{1,96}?)\s*[.¡!¿?]*\s*$",
    re.IGNORECASE,
)

_APP_PREFIX_RE = re.compile(
    r"^(?:(?:la|el|los|las|un|una|mi|mis)\s+)*"
    r"(?:aplicaci[óo]n|programa|app|juego|herramienta|software)\s+"
    r"(?:(?:de|del|para)\s+)?",
    re.IGNORECASE,
)

_NO_ES_APP_RE = re.compile(
    r"\b(archivo|fichero|carpeta|folder|directorio|p[áa]gina|web|url|enlace|"
    r"documento|pdf|imagen|foto|carpeta|v[íi]deo|nota|texto|sesi[óo]n|campus|"
    r"ciclo|puesto\s+de\s+mando|configuraci[óo]n|micr[óo]fono|archivos)\b",
    re.IGNORECASE,
)

_SEARCH_WEB_RE = re.compile(
    r"^\s*(?:por favor\s+)?"
    r"(?:busca|buscar|b[uú]scame|b[uú]squeme|busque|b[uú]squeda|google|bing|duckduckgo)\s+"
    r"(?:(?:(?:un|el|la|los|las)\s+)?(?:resultado|resultados|enlace|enlaces)\s+(?:de|para)\s+)?"
    r"(?:(?:informaci[óo]n|datos|detalles|p[aá]ginas?)\s+(?:sobre|de|para)\s+)?"
    r"(?:en\s+(?:google|bing|duckduckgo|internet|la\s+web|web)\s+)?"
    r"(.{2,120}?)\s*(?:\s+en\s+(?:google|bing|duckduckgo|internet|la\s+web|web))?"
    r"\s*[.¡!¿?]*\s*$",
    re.IGNORECASE,
)

_RESEARCH_RE = re.compile(
    r"^\s*(?:por favor\s+)?"
    r"(?:investiga|investigar|averigua|averiguar|documenta|documentar|"
    r"estudia|estudiar|profundiza|profundizar)\s+"
    r"(?:sobre\s+|acerca\s+de\s+|en\s+la\s+web\s+|en\s+internet\s+|que\s+es\s+|qu[eé]\s+es\s+)?"
    r"(.{2,140}?)\s*[.¡!¿?]*\s*$",
    re.IGNORECASE,
)

_RESEARCH_BUSCA_RE = re.compile(
    r"^\s*(?:por favor\s+)?"
    r"(?:busca|buscar|buscame|busque|dime)\s+"
    r"(?:la\s+|el\s+)?(?:informaci[óo]n|informaci[óo]nes|datos|detalles|"
    r"resumen|cosas|acerca\s+de|sobre)\s+"
    r"(?:de\s+|sobre\s+|acerca\s+de\s+|en\s+la\s+web\s+|en\s+internet\s+)?"
    r"(.{2,140}?)\s*[.¡!¿?]*\s*$",
    re.IGNORECASE,
)

_NO_ES_EQUIPO_RE = re.compile(
    r"\b(el\s+equipo|el\s+ordenador|el\s+pc|el\s+sistema|mi\s+(ordenador|pc|equipo|sistema)|"
    r"mi\s+m[aá]quina|problema(s)?\b|error(es)?\b|fallo(s)?\b|fallos?\b|virus|viruses|"
    r"malware|vulnerabilidad|seguridad|auditor[ií]a)\b",
    re.IGNORECASE,
)

_INSTALL_RE = re.compile(
    r"^\s*(?:por favor\s+)?"
    r"(?:instala|instale|instálame|instalam e|instalar|instalame|"
    r"descarga\s+y\s+instala|descarga\s+e\s+instala|"
    r"pon|ponme|añade|añademe|agrega|instalamelo)\s+"
    r"(?:la\s+|el\s+|los\s+|las\s+|un\s+|una\s+|el\s+programa\s+|"
    r"la\s+aplicaci[óo]n\s+|el\s+software\s+|en\s+mi\s+ordenador\s+)*"
    r"(.{2,50}?)\s*(?:en\s+(?:mi\s+)?(?:ordenador|pc|equipo|m[aá]quina|port[aá]til))?"
    r"\s*[.!¡?¿]*\s*$",
    re.IGNORECASE,
)

_INSTALL_AMBIGUO_RE = re.compile(
    r"^\s*(?:por favor\s+)?"
    r"(?:pon|ponme|añade|añademe|agrega)\s+"
    r"(?:la\s+|el\s+|los\s+|las\s+|un\s+|una\s+|el\s+programa\s+|"
    r"la\s+aplicación\s+|el\s+software\s+|en\s+mi\s+ordenador\s+)*"
    r"(.{2,50}?)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_GITHUB_RE = re.compile(
    r"^\s*(?:por favor\s+)?"
    r"(?:instala|instálame|instalar|descarga|descárgame|baja|pon|añade|consigue)\s+"
    r"(?:la\s+|el\s+|los\s+|las\s+|un\s+|una\s+)*"
    r"(.{2,90}?)\s*(?:de\s+github|en\s+github|desde\s+github|de\s+la\s+github)\s*"
    r"[.!¡?¿]*\s*$",
    re.IGNORECASE,
)

_GITHUB_URL_RE = re.compile(
    r"^\s*(?:por favor\s+)?"
    r"(?:instala|instálame|instalar|descarga|descárgame|baja|pon|añade)\s+"
    r"(?:la\s+|el\s+|los\s+|las\s+|un\s+|una\s+)*"
    r"(?P<ref>(?:https?://)?(?:www\.)?github\.com/[\w.\-]+/[\w.\-]+|"
    r"[\w.\-]+/[\w.\-]+)\s*[.!¡?¿]*\s*$",
    re.IGNORECASE,
)

_DEEP_SI_RE = re.compile(
    r"^\s*(?:"
    r"(?:s[ií]|si|claro|adelante|dale|hazlo|m[aá]s|mas|contin[uú]a|sigue|lee|leeme|"
    r"explica|mira|vamos|hecho|vale|ok|okay|perfecto)\s*"
    r"(?:(?:las|los|el|la)?\s*(?:fuentes|enlaces|textos?|p[aá]ginas?|todo|todos|"
    r"toda|todas|completo|completa|entero|entera|por favor|gracias|ahora|mas)\b[\s,]*)*"
    r"|(?:(?:las|los|el|la)?\s*(?:fuentes|enlaces|textos?|p[aá]ginas?|todo|todos|"
    r"toda|todas|completo|completa|entero|entera)\b[\s,]*)+"
    r")[.!?]*\s*$",
    re.IGNORECASE,
)

_DEEP_NO_RE = re.compile(
    r"^\s*(?:no|nop|nah|nel|bestia|suficiente|basta|listo|gracias|"
    r"con\s+eso|con\s+eso\s+va|ya\s+(?:est[aá]|me\s+val[eé]|vale|basta))\s*"
    r"(?:por favor\s*)?(?:gracias\s*)?[.!?]*\s*$",
    re.IGNORECASE,
)

_CAM_WORD_RE = re.compile(r"\bc[áa]mara\b|\bwebcam\b|\bcam\b", re.IGNORECASE)

_DOC_USE_RE = re.compile(
    r"\b(?:usa|lee|indexa|a[ñn]ade|agrega)\s+(?:la\s+)?carpeta\s+(.+)$", re.IGNORECASE
)

# «carpetas» en plural: «¿cuántos archivos hay en la carpeta X?» es del equipo,
# no de la biblioteca de apuntes.
_DOC_STATUS_RE = re.compile(
    r"\b(qu[ée]|tienes|usas|hay|dime|estado|lista)\b.{0,30}\b(carpetas|apuntes|biblioteca)\b|"
    r"\b(carpetas|apuntes|biblioteca)\b.{0,30}\b(qu[ée]|tienes|hay|cu[aá]nt)",
    re.IGNORECASE,
)

_DOC_REINDEX_RE = re.compile(
    r"\breindexa\b|\bindexa de nuevo\b|\bactualiza (?:la )?biblioteca\b", re.IGNORECASE
)

_DOC_FORGET_RE = re.compile(
    r"\bolvida\b.*\bcarpetas?\b|\bquita\b.*\bcarpetas?\b", re.IGNORECASE
)

_EXEC_RE = re.compile(
    r"^\s*(?:por favor[,.]?\s+)?(ejecuta|lanza|run|escribe|pon|corre|teclea)\b\s+(?:el\s+comando\s+)?(.+)$",
    re.IGNORECASE,
)

_EXEC_IN_RE = re.compile(r"\s+en\s+([\w .\-áéíóúñü]+)$", re.IGNORECASE)

_EXEC_CTX_RE = re.compile(
    r"\b(m[áa]quina|vm|server|ubuntu|windows|debian|linux|consola|terminal)\b",
    re.IGNORECASE,
)

_CLIMA_RE = re.compile(
    r"\b(clima|tiempo|temperatura|lluvia|llover|har[aá] calor|fr[ií]o|soleado)\b",
    re.IGNORECASE,
)

_NOTICIAS_RE = re.compile(
    r"\b(notici|novedad|nuev|actualidad|lanzamiento|anuncio)\w*\b", re.IGNORECASE
)

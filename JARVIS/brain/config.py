"""Configuración central del brain. Lee brain/.env, con valores por defecto."""

import os
from pathlib import Path

from dotenv import load_dotenv

# Para registrar los fallos que se tragan a proposito.
from errores import silenciado

BRAIN_DIR = Path(__file__).resolve().parent
ROOT_DIR = BRAIN_DIR.parent
ASSETS_DIR = ROOT_DIR / "assets"

# Cifrado opcional de .env y keys.env.
# La clave de cifrado se provee vía JARVIS_ENV_KEY (base64 de 32 bytes).
# Si se pone, los ficheros .env / keys.env pueden estar cifrados con Fernet
# y se descifran al cargar. Si no se pone, se leen en texto claro.
_ENV_KEY = os.environ.get("JARVIS_ENV_KEY", "").strip()
_FERNET = None
if _ENV_KEY:
    try:
        from cryptography.fernet import Fernet

        _FERNET = Fernet(_ENV_KEY.encode())
    except Exception as _exc:
        silenciado(_exc, "config.py.fernet_init")
        _FERNET = None


def _descifrar_si_es_necesario(contenido: bytes) -> bytes:
    """Si el contenido empieza con el token de Fernet, lo descifra."""
    if _FERNET is None:
        return contenido
    try:
        return _FERNET.decrypt(contenido)
    except Exception:
        # No es un token Fernet valido: se asume texto claro.
        return contenido


_env_file = os.environ.get("JARVIS_ENV_FILE", "").strip()
ENV_FILE = Path(_env_file) if _env_file else None
if ENV_FILE is not None:
    load_dotenv(ENV_FILE)
load_dotenv(BRAIN_DIR / ".env")

# Directorio de datos persistente (venv + db), fuera de la instalación.
# La app lo inyecta vía JARVIS_DATA_DIR; en desarrollo cae en brain/db.
_DATA_DIR = Path(os.environ.get("JARVIS_DATA_DIR", "").strip() or (BRAIN_DIR / "db"))
try:
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass
DATA_DIR = _DATA_DIR


# Fuente única de verdad para las claves: keys.env manda sobre brain/.env, para
# que el launcher y el brain nunca divergan (incidente del token Discord).
#
# Se buscan dos sitios porque son los dos que sobreviven a una actualización:
#   · %APPDATA%/JARVIS/keys.env  -> Windows (instalador y app de escritorio)
#   · DATA_DIR/keys.env          -> Linux, NAS y Docker (el volumen /data)
#
# El segundo es el que faltaba: en un contenedor, APPDATA no existe, asi que las
# claves que se ponian en /setup se guardaban dentro del contenedor y se perdian
# en cuanto se recreaba. Ahora van al volumen y sobreviven a la actualizacion.
def _cargar_claves(ruta: Path) -> None:
    try:
        if not ruta.is_file():
            return
        raw = ruta.read_bytes()
        texto = _descifrar_si_es_necesario(raw).decode("utf-8-sig")
        for _line in texto.splitlines():
            _line = _line.strip()
            if not _line or _line.startswith("#") or "=" not in _line:
                continue
            _k, _, _v = _line.partition("=")
            _k, _v = _k.strip(), _v.strip().strip('"')
            if _k and _v:
                os.environ[_k] = _v
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "config.py.modulo")


_appd = os.environ.get("APPDATA", "")
KEYS_ENV_PATH = (Path(_appd) / "JARVIS" if _appd else DATA_DIR) / "keys.env"


def _cargar_archivos_claves() -> None:
    for ruta in dict.fromkeys((BRAIN_DIR / "keys.env", DATA_DIR / "keys.env", KEYS_ENV_PATH)):
        _cargar_claves(ruta)


_cargar_archivos_claves()


def _get(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


class Config:
    BRAIN_DIR = BRAIN_DIR
    ROOT_DIR = ROOT_DIR
    ASSETS_DIR = ASSETS_DIR

    # API keys
    GROQ_API_KEY = _get("GROQ_API_KEY")
    GEMINI_API_KEY = _get("GEMINI_API_KEY")
    OPENROUTER_API_KEY = _get("OPENROUTER_API_KEY")

    # Integraciones
    GOOGLE_CALENDAR_CREDENTIALS_PATH = _get(
        "GOOGLE_CALENDAR_CREDENTIALS_PATH",
        str(BRAIN_DIR / "credentials" / "google_calendar.json"),
    )
    SPOTIFY_CLIENT_ID = _get("SPOTIFY_CLIENT_ID")
    SPOTIFY_CLIENT_SECRET = _get("SPOTIFY_CLIENT_SECRET")
    WEATHER_API_KEY = _get("WEATHER_API_KEY")
    WEATHER_UNIT = _get("WEATHER_UNIT", "metric")

    # Fallback local
    OLLAMA_HOST = _get("OLLAMA_HOST", "http://localhost:11434")
    FALLBACK_MODEL = _get("FALLBACK_MODEL", "llama3.2:1b")

    # Embeddings de la memoria semántica. En Docker no hay Ollama: con
    # GEMINI_API_KEY la memoria funciona sin instalar nada más.
    #   auto   -> Gemini si hay clave; si no, Ollama; si no, léxico.
    #   gemini / ollama / lexico -> forzar uno.
    EMBED_BACKEND = _get("EMBED_BACKEND", "auto").lower()
    GEMINI_EMBED_MODEL = _get("GEMINI_EMBED_MODEL", "gemini-embedding-001")
    GEMINI_EMBED_DIM = int(_get("GEMINI_EMBED_DIM", "768") or 768)
    OLLAMA_EMBED_MODEL = _get("OLLAMA_EMBED_MODEL", "nomic-embed-text")
    OLLAMA_EMBED_DIM = int(_get("OLLAMA_EMBED_DIM", "768") or 768)
    # Similitud mínima para que un recuerdo semántico entre en el contexto.
    # Vacío = la calibración por motor (0,62 Gemini / 0,60 Ollama).
    SEMANTIC_MIN_SCORE = _get("SEMANTIC_MIN_SCORE", "")

    # Riesgo / auditoría
    AUDIT_LOG_RETENTION_DAYS = int(_get("AUDIT_LOG_RETENTION_DAYS", "30"))
    CONFIRMATION_TIMEOUT_SECONDS = int(_get("CONFIRMATION_TIMEOUT_SECONDS", "30"))

    # Contexto
    CONTEXT_WINDOW_MESSAGES = int(_get("CONTEXT_WINDOW_MESSAGES", "15"))

    # Voz
    WAKE_WORD = _get("WAKE_WORD", "jarvis").lower()
    STT_MODEL = _get("STT_MODEL", "whisper-large-v3")
    TTS_BACKEND = _get("TTS_BACKEND", "auto").strip().lower()
    TTS_VOICE = _get("TTS_VOICE", "es_ES-davefx-medium")
    TTS_SPEED = float(_get("TTS_SPEED", "1.05"))
    RECALL_ENABLED = True
    CONVERSATION_SILENCE_SECONDS = float(_get("CONVERSATION_SILENCE_SECONDS", "0.75"))
    MIC_SAMPLE_RATE = int(_get("MIC_SAMPLE_RATE", "16000"))
    MIC_DEVICE = int(_get("MIC_DEVICE", "0") or 0)

    # Cola autónoma: ejecutar acciones de bajo riesgo sin confirmación humana
    # constante. Pon JARVIS_AQ_AUTO_BAJO_RIESGO=1 para activar.
    AUTO_EJECUTAR_BAJO_RIESGO = _get(
        "JARVIS_AQ_AUTO_BAJO_RIESGO", "0"
    ).strip().lower() in ("1", "true", "si", "sí", "yes", "on")

    # Aprobación automática de permisos de OpenCode (autonomía con correa).
    # off = todo lo decide el señor; low/medium = se auto-aprueba hasta ese
    # nivel de riesgo con decisión "once" (una sola vez, nunca "siempre").
    # HIGH y CRITICAL siempre preguntan, diga lo que diga esta variable.
    AUTO_APROBAR = _get("JARVIS_AUTO_APROBAR", "off").strip().lower()
    # Tope de auto-aprobaciones por tarea: pasado esto, vuelve a preguntar
    # aunque el riesgo sea bajo (una tarea no debería pedir 100 permisos).
    AUTO_APROBAR_MAX = int(_get("JARVIS_AUTO_APROBAR_MAX", "10") or 10)
    # Presupuesto de tiempo por tarea (minutos, 0 = sin límite). Pasado esto
    # la tarea se para sola y se dice por qué: una autonomía sin techo no
    # es autonomía, es una factura.
    TAREA_MINUTOS_MAX = float(_get("JARVIS_TAREA_MINUTOS_MAX", "180") or 180)

    # Puente Discord (DM privado con el propietario)
    DISCORD_BOT_TOKEN = _get("DISCORD_BOT_TOKEN")
    DISCORD_OWNER_ID = _get("DISCORD_OWNER_ID")
    DISCORD_PREFIX = _get("DISCORD_PREFIX", "")

    # Invitado VirtualBox (Guest Control dentro de las VMs)
    VBOX_GUEST_USER = _get("VBOX_GUEST_USER")
    VBOX_GUEST_PASSWORD = _get("VBOX_GUEST_PASSWORD")

    # Campus AVIESAU (Moodle del ciclo)
    CAMPUS_USER = _get("CAMPUS_USER")
    CAMPUS_PASSWORD = _get("CAMPUS_PASSWORD")
    CAMPUS_URL = _get("CAMPUS_URL", "https://av.ciclosallerulloa.gal")

    # Raspberry Pi "lucillas" (SSH en 22) + Nextcloud en el mismo servidor
    RASPBERRY_HOST = _get("RASPBERRY_HOST", "lucillas.ddns.net")
    RASPBERRY_PORT = _get("RASPBERRY_PORT", "22")
    RASPBERRY_USER = _get("RASPBERRY_USER")
    RASPBERRY_PASSWORD = _get("RASPBERRY_PASSWORD")
    NEXTCLOUD_URL = _get("NEXTCLOUD_URL", "https://lucillas.ddns.net/nextcloud")
    NEXTCLOUD_USER = _get("NEXTCLOUD_USER")
    NEXTCLOUD_PASSWORD = _get("NEXTCLOUD_PASSWORD")

    # WordPress (REST API + contraseña de aplicación: sin plugin necesario.
    # La contraseña se crea en el WP: Usuarios → Perfil → Contraseñas
    # de aplicación.)
    WORDPRESS_URL = _get("WORDPRESS_URL")
    WORDPRESS_USER = _get("WORDPRESS_USER")
    WORDPRESS_APP_PASSWORD = _get("WORDPRESS_APP_PASSWORD")

    # SSH genérico: de JARVIS a cualquier equipo (JSON en una variable).
    # Ejemplo: {"casa": {"host": "192.168.1.50", "port": 22,
    #                      "user": "lucas", "password": "..."}}
    # Con "key": "/data/ssh/id_casa" en vez de password si hay clave.
    SSH_HOSTS = _get("SSH_HOSTS", "")
    # Claves de host fijadas: {"casa": "ssh-ed25519 AAAA..."} (lo más
    # seguro). Sin esto se usa el fichero de claves conocidas.
    SSH_HOST_KEYS = _get("SSH_HOST_KEYS", "")
    SSH_KNOWN_HOSTS = _get("SSH_KNOWN_HOSTS", "")
    # SSH_ACEPTAR_HOST=1 acepta UNA vez la clave de un equipo nuevo.
    SSH_ACEPTAR_HOST = _get("SSH_ACEPTAR_HOST", "0").strip().lower() in (
        "1",
        "true",
        "si",
        "sí",
        "yes",
        "on",
    )

    # VirusTotal (análisis de ficheros/URLs)
    VIRUSTOTAL_API_KEY = _get("VIRUSTOTAL_API_KEY")

    # Avisos push al móvil (ntfy.sh; tema propio opcional)
    NTIFY_TOPIC = _get("NTIFY_TOPIC", "")

    # Visión
    SCREEN_ANALYSIS_MODE = _get("SCREEN_ANALYSIS_MODE", "continuous")
    SCREEN_CAPTURE_INTERVAL_SECONDS = int(_get("SCREEN_CAPTURE_INTERVAL_SECONDS", "5"))

    # ------------------------------------------------------------------ #
    # Memoria persistente · Mem0 OSS autoalojado
    # ------------------------------------------------------------------ #
    # La memoria deJARVIS es un servicio aparte (Mem0 OSS + PostgreSQL/pgvector)
    # que corre en el mismo NAS. Aquí solo hay dirección y política; el
    # cliente HTTP vive en memory/mem0_client.py y la politica en
    # memory/manager.py. Ningun modulo habla con Mem0 directamente.
    #
    # MEMORY_ENABLED=0 apaga TODO y JARVIS sigue igual, con su SQLite y su
    # Qdrant de siempre. La memoria nueva es una MAS, no un sustituto: si el
    # servicio se cae, no se rompe la conversacion.
    MEMORY_ENABLED = _get("MEMORY_ENABLED", "1").strip().lower() in (
        "1",
        "true",
        "si",
        "sí",
        "yes",
        "on",
    )
    MEM0_URL = _get("MEM0_URL", "http://mem0:8888").rstrip("/")
    # El servidor OSS acepta un X-API-Key por usuario. Si la instancia lleva
    # AUTH_DISABLED=true (que es lo recomendado en una red domestica) esta
    # vacia y no hace falta.
    MEM0_API_KEY = _get("MEM0_API_KEY")
    # Identidad estable. Con uno solo JARVIS es de un usuario y vale "default".
    # El sistema esta preparado para varios sin tocar nada mas.
    MEMORY_USER_ID = _get("MEMORY_USER_ID", "default")
    # Cuantos recuerdos se meten en el prompt. Mas es mas contexto y mas
    # latencia; menos es contexto insuficiente.
    MEMORY_MAX_RESULTS = int(_get("MEMORY_MAX_RESULTS", "5"))
    # Cada cuanto se reintenta si Mem0 no responde. La memoria es
    # degradable: se avisa en el log y se sigue contestando.
    MEMORY_RETRY_SECONDS = int(_get("MEMORY_RETRY_SECONDS", "30"))
    MEMORY_TIMEOUT = float(_get("MEMORY_TIMEOUT", "6"))
    # Si el señor dice "recuerda X", se guarda siempre. Con esto a 0 solo se
    # guarda lo que el analizador vea claro, y las peticiones explicitas se
    # ignorarian.
    MEMORY_RESPETA_PETICION = _get("MEMORY_RESPETA_PETICION", "1").strip().lower() in (
        "1",
        "true",
        "si",
        "sí",
        "yes",
        "on",
    )
    # Guardar solo lo que dura. Con esto a 0 se guarda cada conversacion, que
    # es justo lo que NO hay que hacer.
    MEMORY_SOLO_UTILES = _get("MEMORY_SOLO_UTILES", "1").strip().lower() in (
        "1",
        "true",
        "si",
        "sí",
        "yes",
        "on",
    )

    # Puertos
    BRAIN_HOST = _get("BRAIN_HOST", "127.0.0.1")
    BRAIN_PORT = int(_get("BRAIN_PORT", "8000"))

    # Model Router
    GROQ_MODEL_FAST = _get("GROQ_MODEL_FAST", "openai/gpt-oss-120b")
    GROQ_MODEL_LIGHT = _get("GROQ_MODEL_LIGHT", "openai/gpt-oss-20b")
    GROQ_MODEL_VISION = _get("GROQ_MODEL_VISION", "openai/gpt-oss-120b")
    # Modelos de relevo cuando el principal agota su cupo (en orden).
    GROQ_MODELOS_RESERVA = tuple(
        m.strip()
        for m in _get(
            "GROQ_MODELOS_RESERVA",
            "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b",
        ).split(",")
        if m.strip()
    )
    GEMINI_MODEL_HEAVY = _get("GEMINI_MODEL_HEAVY", "gemini-3.6-flash")
    OPENROUTER_MODEL = _get("OPENROUTER_MODEL", "openai/gpt-4o-mini")
    OPENROUTER_VISION_MODEL = _get("OPENROUTER_VISION_MODEL", "openai/gpt-4o-mini")
    GEMINI_VISION_MODEL = _get("GEMINI_VISION_MODEL", "gemini-3.6-flash")

    # ------------------------------------------------------------------ #
    # AI Gateway (brain/ai_gateway)
    # ------------------------------------------------------------------ #
    # La API oficial de Groq es compatible con OpenAI: mismo formato de
    # /chat/completions, mismo streaming por Server-Sent Events. Se llama por
    # HTTP con urllib para poder emitir cada trozo por el bus y cortar a mitad.
    GROQ_BASE_URL = _get("GROQ_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/")
    # Los tres modelos por tipo de tarea. Si GROQ_FAST_MODEL / REASONING /
    # DEFAULT no se ponen, se caen a los nombres antiguos de arriba, para que
    # una instalacion que ya funciona no se quede sin modelos.
    GROQ_DEFAULT_MODEL = _get("GROQ_DEFAULT_MODEL", "")
    GROQ_FAST_MODEL = _get("GROQ_FAST_MODEL", "")
    GROQ_REASONING_MODEL = _get("GROQ_REASONING_MODEL", "")
    GROQ_TEMPERATURE = float(_get("GROQ_TEMPERATURE", "0.7"))
    GROQ_MAX_TOKENS = int(_get("GROQ_MAX_TOKENS", "0") or 0)

    # Tiempos y reintentos del gateway, compartidos por todos los proveedores.
    LLM_TIMEOUT_SECONDS = float(_get("LLM_TIMEOUT_SECONDS", "45"))
    LLM_MAX_RETRIES = int(_get("LLM_MAX_RETRIES", "2"))
    LLM_MAX_CONCURRENT = int(_get("LLM_MAX_CONCURRENT", "4"))
    # Streaming y herramientas se pueden apagar sin tocar codigo.
    LLM_STREAM_ENABLED = _get("LLM_STREAM_ENABLED", "1").strip().lower() in (
        "1",
        "true",
        "si",
        "sí",
        "yes",
        "on",
    )
    LLM_TOOLS_ENABLED = _get("LLM_TOOLS_ENABLED", "1").strip().lower() in (
        "1",
        "true",
        "si",
        "sí",
        "yes",
        "on",
    )

    # Cuantos caracteres de contexto (memoria, documentos, apuntes, misión,
    # estado) caben como mucho en una peticion. El prompt de sistema y el
    # historial NO cuentan: los pone siempre el camino de conversacion. Con lo
    # que cabe, lo que no se puede guardar se recorta y se avisa, en vez de
    # reventar la ventana del modelo (o el bolsillo del que paga la API).
    CONTEXT_MAX_CHARS = int(_get("CONTEXT_MAX_CHARS", "6000"))

    DB_PATH = str(DATA_DIR / "jarvis.db")
    QDRANT_PATH = str(DATA_DIR / "qdrant")
    AUDIO_THEME_PATH = _get(
        "AUDIO_THEME_PATH", str(ASSETS_DIR / "audio" / "wake-up-theme.mp3")
    )

    @classmethod
    def has_any_key(cls) -> bool:
        cls.recargar_claves()
        return bool(cls.GROQ_API_KEY or cls.GEMINI_API_KEY or cls.OPENROUTER_API_KEY)

    @classmethod
    def has_key(cls, provider: str) -> bool:
        cls.recargar_claves()
        return bool(getattr(cls, f"{provider.upper()}_API_KEY", ""))

    @classmethod
    def recargar_claves(cls) -> None:
        """Relee GROQ/GEMINI/OPENROUTER del entorno y de keys.env sin reiniciar.

        Config se congelaba al importar: si la clave se ponia despues en
        /setup o venia en keys.env tras el arranque, el panel seguia
        diciendo "sin clave". Ahora el estado de proveedores la relee."""
        try:
            _cargar_archivos_claves()
        except Exception as _exc:
            silenciado(_exc, "config.py.recargar_claves")
        for _k in ("GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
            _v = (os.environ.get(_k, "") or "").strip()
            if _v:
                setattr(cls, _k, _v)


# --------------------------------------------------------------------------- #
# CLI para cifrado/descifrado de .env y keys.env (Problema #8 - .env en claro)
# --------------------------------------------------------------------------- #
def _generar_clave() -> str:
    """Genera una nueva clave Fernet en base64."""
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode()


def _cifrar_fichero(ruta: Path, clave_b64: str) -> None:
    """Cifra un fichero .env o keys.env con Fernet."""
    from cryptography.fernet import Fernet

    fernet = Fernet(clave_b64.encode())
    datos = ruta.read_bytes()
    # Si ya empieza con el token de Fernet, ya esta cifrado: no tocamos.
    if datos.startswith(b"gAAAA"):
        print(f"Ya esta cifrado: {ruta}")
        return
    cifrado = fernet.encrypt(datos)
    ruta.write_bytes(cifrado)
    print(f"Cifrado: {ruta}")


def _descifrar_fichero(ruta: Path, clave_b64: str) -> None:
    """Descifra un fichero .env o keys.env con Fernet."""
    from cryptography.fernet import Fernet

    fernet = Fernet(clave_b64.encode())
    datos = ruta.read_bytes()
    if not datos.startswith(b"gAAAA"):
        print(f"No esta cifrado: {ruta}")
        return
    descifrado = fernet.decrypt(datos)
    ruta.write_bytes(descifrado)
    print(f"Descifrado: {ruta}")


def _listar_ficheros_env() -> list[Path]:
    """Devuelve los ficheros .env / keys.env existentes."""
    candidatos = [
        BRAIN_DIR / ".env",
        DATA_DIR / "keys.env",
        BRAIN_DIR / "keys.env",
    ]
    return [p for p in candidatos if p.is_file()]


def _cmd_encrypt(clave_b64: str) -> int:
    for p in _listar_ficheros_env():
        _cifrar_fichero(p, clave_b64)
    return 0


def _cmd_decrypt(clave_b64: str) -> int:
    for p in _listar_ficheros_env():
        _descifrar_fichero(p, clave_b64)
    return 0


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Utilidades de configuracion de JARVIS"
    )
    sub = parser.add_subparsers(dest="comando")

    p_gen = sub.add_parser(
        "generar-clave", help="Genera una clave Fernet para JARVIS_ENV_KEY"
    )
    p_enc = sub.add_parser("encrypt", help="Cifra .env y keys.env con la clave dada")
    p_enc.add_argument("clave", help="Clave Fernet en base64")
    p_dec = sub.add_parser("decrypt", help="Descifra .env y keys.env con la clave dada")
    p_dec.add_argument("clave", help="Clave Fernet en base64")

    args = parser.parse_args()

    if args.comando == "generar-clave":
        print(_generar_clave())
    elif args.comando == "encrypt":
        raise SystemExit(_cmd_encrypt(args.clave))
    elif args.comando == "decrypt":
        raise SystemExit(_cmd_decrypt(args.clave))
    else:
        parser.print_help()

"""Memoria semántica con Qdrant (modo local embebido, sin servidor).

Cuando el historial supera CONTEXT_WINDOW_MESSAGES, se indexan los mensajes en
Qdrant local para recuperar cosas de conversaciones largas (sección 11, bloque 9).

Hay tres motores de embeddings, en este orden:

1. **Gemini** (`gemini-embedding-001`) si hay `GEMINI_API_KEY`. Es el que
   funciona dentro de Docker sin instalar nada más: la clave ya viaja en el
   compose y el contenedor no tiene Ollama.
2. **Ollama** local (`nomic-embed-text`) para el escritorio, donde ya está.
3. **Hash de palabras** (Jaccard) si no hay ninguno. NO es semántico y se dice:
   `modo == "lexico"`.

Cada motor guarda sus vectores en su PROPIA colección
(`jarvis_semantic_<motor>_<dim>`): los 768 de Gemini/Ollama y los 384 del hash
no se pueden mezclar en la misma colección, y mezclarlos daría resultados
silenciosamente basura. El modo léxico conserva la colección histórica
`jarvis_semantic` para no perder el índice que ya hubiera.
"""

import atexit
import hashlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from config import Config
from errores import silenciado

log = logging.getLogger("memory.semantic")

try:
    from qdrant_client import QdrantClient
    from qdrant_client.models import Distance, VectorParams

    _HAS_QDRANT = True
except Exception as e:  # pragma: no cover
    _HAS_QDRANT = False
    log.warning("qdrant-client no disponible: %s", e)


_DIM_LEXICO = 384
_COLECCION_LEXICA = "jarvis_semantic"

# El modelo de embeddings de Gemini. `gemini-embedding-001` es el vigente;
# `text-embedding-004` (768) sigue aceptándose si alguien lo fija a mano.
_GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "{modelo}:embedContent?key={clave}"
)

_ollama_up = {"t": 0.0, "v": False}
_OLLAMA_UP_TTL = 8.0


class _SinEmbeddings(Exception):
    """El motor elegido no puede dar vectores.

    `definitivo` decide si se cambia de motor para el resto del proceso (clave
    inválida, modelo que no existe) o si solo se salta esta llamada (un corte
    de red puntual). Cambiar de motor a la primera caída de red dejaría a
    JARVIS en modo léxico hasta reiniciar, que es peor que no indexar un
    mensaje.
    """

    def __init__(self, motivo: str, definitivo: bool = True):
        super().__init__(motivo)
        self.motivo = motivo
        self.definitivo = definitivo


def _ollama_reachable() -> bool:
    """¿Responde el puerto de Ollama? Cacheado 8s para no penalizar mensajes."""
    now = time.time()
    if now - _ollama_up["t"] <= _OLLAMA_UP_TTL:
        return _ollama_up["v"]
    ok = False
    try:
        import socket

        u = urllib.parse.urlsplit(Config.OLLAMA_HOST)
        host = (u.hostname or "127.0.0.1").lower()
        if host == "localhost":
            host = "127.0.0.1"
        s = socket.create_connection((host, u.port or 11434), timeout=1.0)
        s.close()
        ok = True
    except Exception:
        ok = False
    _ollama_up["t"] = now
    _ollama_up["v"] = ok
    return ok


def _normalizar(vector: list[float]) -> list[float]:
    """Norma 1: Qdrant compara por coseno, pero un vector sin normalizar
    invita a comparar peras con manzanas si algún día se cambia la métrica."""
    norma = (sum(x * x for x in vector) ** 0.5) or 1.0
    return [x / norma for x in vector]


class SemanticMemory:
    def __init__(self):
        # 'semantico' si hay embeddings de verdad; 'lexico' si se
        # esta usando el hash de palabras (y hay que decirlo).
        self.modo = "lexico"
        self.motor = "lexico"
        self._resuelto = False
        self._client = None
        self._collection = _COLECCION_LEXICA
        self._dim = _DIM_LEXICO
        self._creadas: set = set()
        self._tokens_cache: dict = {}

    # ---------- elección de motor ----------
    def _clave_gemini(self) -> str:
        return (
            getattr(Config, "GEMINI_API_KEY", "")
            or os.environ.get("GEMINI_API_KEY", "")
        ).strip()

    def _resolver_motor(self) -> None:
        """Elige el motor una sola vez por proceso (o hasta que se caiga)."""
        if self._resuelto:
            return
        self._resuelto = True
        pedido = (getattr(Config, "EMBED_BACKEND", "auto") or "auto").lower()
        if pedido == "lexico":
            return
        if pedido in ("auto", "gemini") and self._clave_gemini():
            self.motor = "gemini"
            self._dim = max(64, int(getattr(Config, "GEMINI_EMBED_DIM", 768) or 768))
            self.modo = "semantico"
            self._collection = f"jarvis_semantic_gemini_{self._dim}"
            log.info(
                "memoria semántica: embeddings de Gemini (%s, %s dims)",
                getattr(Config, "GEMINI_EMBED_MODEL", ""),
                self._dim,
            )
            return
        if pedido in ("auto", "ollama") and _ollama_reachable():
            self.motor = "ollama"
            self._dim = max(64, int(getattr(Config, "OLLAMA_EMBED_DIM", 768) or 768))
            self.modo = "semantico"
            self._collection = f"jarvis_semantic_ollama_{self._dim}"
            log.info(
                "memoria semántica: embeddings de Ollama (%s, %s dims)",
                getattr(Config, "OLLAMA_EMBED_MODEL", ""),
                self._dim,
            )
            return
        # Sin Gemini ni Ollama: se queda el hash léxico, y se dice.
        self.motor = "lexico"
        self._dim = _DIM_LEXICO
        self.modo = "lexico"
        self._collection = _COLECCION_LEXICA

    def _usar_lexico(self, motivo: str) -> None:
        """Baja a modo léxico y CREA otra colección, no mezcla dimensiones."""
        if self.motor == "lexico":
            return
        anterior = self.motor
        self.motor = "lexico"
        self._dim = _DIM_LEXICO
        self.modo = "lexico"
        self._collection = _COLECCION_LEXICA
        self._resuelto = True
        log.warning(
            "memoria semántica: %s no puede dar vectores (%s); se sigue en modo léxico",
            anterior,
            motivo,
        )

    def espacio(self, base: str = "jarvis_semantic") -> tuple[str, int]:
        """Nombre de colección y ancho de vector para `base`.

        Lo usa también la biblioteca de apuntes. En modo léxico devuelve el
        nombre histórico (`jarvis_docs`) para no tirar el índice existente;
        con embeddings de verdad usa un nombre por motor y dimensión.
        """
        self._resolver_motor()
        if base == "jarvis_semantic":
            return self._collection, self._dim
        if self.motor == "lexico":
            return base, self._dim
        return f"{base}_{self.motor}_{self._dim}", self._dim

    def _ensure(self):
        self._resolver_motor()
        if self._client is None and _HAS_QDRANT:
            try:
                os.makedirs(Config.QDRANT_PATH, exist_ok=True)
                self._client = QdrantClient(path=Config.QDRANT_PATH)
            except Exception as e:
                # Puede ser que la carpeta venga de una instalacion en la que
                # el servidor corria como root y ahora corre como el usuario
                # `jarvis`: entonces el `.lock` de Qdrant no se puede abrir
                # y la memoria semantica se queda muda, sin decir nada.
                #
                # El indice semantico es una CACHE: se puede reconstruir. Si
                # la carpeta no es utilizable, se aparta y se empieza de
                # cero, en vez de perder la memoria para siempre.
                log.warning("Qdrant local no arranco: %s", e)
                self._client = None
                try:
                    import shutil

                    obsoleto = f"{Config.QDRANT_PATH}.obsoleto-{int(time.time())}"
                    shutil.move(Config.QDRANT_PATH, obsoleto)
                    os.makedirs(Config.QDRANT_PATH, exist_ok=True)
                    log.warning(
                        "la carpeta de Qdrant se aparto a %s y se "
                        "reconstruye desde cero",
                        obsoleto,
                    )
                    self._client = QdrantClient(path=Config.QDRANT_PATH)
                except Exception as e2:
                    log.warning("Qdrant local sigue sin arrancar: %s", e2)
                    self._client = None
        if self._client is not None and self._collection not in self._creadas:
            try:
                if not self._client.collection_exists(self._collection):
                    self._client.create_collection(
                        collection_name=self._collection,
                        vectors_config=VectorParams(
                            size=self._dim, distance=Distance.COSINE
                        ),
                    )
                self._creadas.add(self._collection)
            except Exception as e:
                log.warning(
                    "no se pudo preparar la colección %s: %s", self._collection, e
                )
        return self._client

    def cerrar(self) -> None:
        """Cierra Qdrant de forma ordenada.

        Sin esto, al salir el proceso el destructor de `qdrant-client` intenta
        cerrar la base durante el apagado del intérprete y revienta con
        «ImportError: sys.meta_path is None». No rompe nada, pero imprime una
        traza que parece un fallo cuando en realidad JARVIS se ha parado bien,
        y eso hace que el que lee el log se preocupe por lo que no pasa.
        """
        cliente, self._client = self._client, None
        if cliente is None:
            return
        try:
            cliente.close()
        except Exception as e:
            log.debug("Qdrant no se pudo cerrar limpiamente: %s", e)

    # ---------- embeddings ----------
    def _gemini_embed(self, texto: str) -> list[float]:
        """Vector de Gemini. Sin SDK: una petición HTTPS y ya.

        `gemini-embedding-001` devuelve 3072 dimensiones por defecto; se piden
        `GEMINI_EMBED_DIM` (768) para que la colección no cargue con vectores
        de 12 KB cada uno. Con dimensiones reducidas la API NO normaliza, así
        que se normaliza aquí.
        """
        clave = self._clave_gemini()
        if not clave:
            raise _SinEmbeddings("sin GEMINI_API_KEY")
        modelo = (
            getattr(Config, "GEMINI_EMBED_MODEL", "") or "gemini-embedding-001"
        ).strip()
        url = _GEMINI_URL.format(
            modelo=urllib.parse.quote(modelo), clave=urllib.parse.quote(clave)
        )
        cuerpo = json.dumps(
            {
                "model": f"models/{modelo}",
                "content": {"parts": [{"text": texto}]},
                "outputDimensionality": self._dim,
            }
        ).encode("utf-8")
        peticion = urllib.request.Request(
            url, cuerpo, {"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(peticion, timeout=12) as r:
                datos = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            # 400/401/403/404 son de configuración (clave o modelo): no se
            # arreglan reintentando. 429/5xx sí son pasajeros.
            definitivo = e.code in (400, 401, 403, 404)
            detalle = ""
            try:
                detalle = " ".join(e.read(300).decode("utf-8", "replace").split())
            except Exception as _exc:
                silenciado(_exc, "memory/semantic.py._gemini_embed")
            raise _SinEmbeddings(f"HTTP {e.code} {detalle[:120]}".strip(), definitivo)
        except Exception as e:
            raise _SinEmbeddings(str(e)[:160], definitivo=False)
        valores = (datos.get("embedding") or {}).get("values") or []
        if not valores:
            raise _SinEmbeddings("respuesta sin vector", definitivo=False)
        vector = [float(x) for x in valores[: self._dim]]
        if len(vector) != self._dim:
            raise _SinEmbeddings(
                f"el modelo devolvió {len(vector)} dimensiones, se esperaban "
                f"{self._dim}",
                definitivo=True,
            )
        return _normalizar(vector)

    def _ollama_embed(self, texto: str) -> list[float]:
        """Vector de Ollama (`/api/embed`, el endpoint vigente)."""
        if not _ollama_reachable():
            raise _SinEmbeddings("Ollama no responde")
        url = f"{Config.OLLAMA_HOST.rstrip('/')}/api/embed"
        cuerpo = json.dumps(
            {
                "model": getattr(Config, "OLLAMA_EMBED_MODEL", "nomic-embed-text"),
                "input": texto,
            }
        ).encode("utf-8")
        peticion = urllib.request.Request(
            url, cuerpo, {"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(peticion, timeout=10) as r:
                datos = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise _SinEmbeddings(f"HTTP {e.code}", e.code in (400, 404))
        except Exception as e:
            raise _SinEmbeddings(str(e)[:160], definitivo=False)
        vector = datos.get("embeddings")
        if not (isinstance(vector, list) and vector and isinstance(vector[0], list)):
            raise _SinEmbeddings("respuesta sin vector", definitivo=False)
        valores = [float(x) for x in vector[0][: self._dim]]
        if len(valores) != self._dim:
            raise _SinEmbeddings(
                f"el modelo devolvió {len(valores)} dimensiones, se esperaban "
                f"{self._dim}",
                definitivo=True,
            )
        return _normalizar(valores)

    def _embed(self, texto: str):
        """El vector de un texto, o None si el motor falló de forma pasajera.

        ANTES: la ruta era `/api/embeddings` (la vieja; ahora es
        `/api/embed`) y el modelo `llama3.2:1b`, que es un LLM de CHAT, no
        un modelo de embeddings. O sea que, aun con Ollama levantado, el
        vector no habria sido de 384 dimensiones ni de embeddings reales.

        Y sin Ollama se caia a `_hash_embedding`, que es una bolsa de
        palabras con MD5: coincidencia LEXICA, no semantica. Y no se decia.

        AHORA: Gemini primero (funciona en Docker), Ollama después, y si no
        hay ninguno se marca `self.modo = "lexico"` para que quien lo mire sepa
        lo que esta pasando en vez de creer que es semantico.
        """
        self._resolver_motor()
        texto = (texto or "").strip()
        if not texto:
            return None
        if self.motor == "gemini":
            try:
                return self._gemini_embed(texto[:8000])
            except _SinEmbeddings as exc:
                if exc.definitivo:
                    self._usar_lexico(exc.motivo)
                else:
                    log.info(
                        "embeddings de Gemini no disponibles ahora: %s", exc.motivo
                    )
                    return None
        if self.motor == "ollama":
            try:
                return self._ollama_embed(texto[:8000])
            except _SinEmbeddings as exc:
                if exc.definitivo:
                    self._usar_lexico(exc.motivo)
                else:
                    log.info(
                        "embeddings de Ollama no disponibles ahora: %s", exc.motivo
                    )
                    return None
        return self._hash_embedding(texto, self._dim)

    @staticmethod
    def _hash_embedding(text: str, dim: int) -> list[float]:
        """Embedding determinista basado en tokens (substitute cuando no hay Ollama).

        OJO: es un `@staticmethod`. Al reescribir `_embed` se habia perdido el
        decorador, y entonces `self._hash_embedding(texto, self._dim)` pasaba
        tres valores a un metodo de dos: reventaba con TypeError, el `except`
        de `search` se lo tragaba, y la busqueda semantica devolvia []
        SIEMPRE, sin decir nada.
        """
        vec = [0.0] * dim
        tokens = re.findall(r"\w+", text.lower())
        for t in tokens:
            h = int(hashlib.md5(t.encode()).hexdigest(), 16)
            vec[h % dim] += 1.0
        norm = (sum(x * x for x in vec) ** 0.5) or 1.0
        return [x / norm for x in vec]

    # ---------- API ----------
    def add(self, role: str, content: str, created_at: str = "") -> None:
        client = self._ensure()
        if not client:
            return
        try:
            from qdrant_client.models import PointStruct

            vector = self._embed(content)
            if not vector:
                return
            point_id = int(
                hashlib.md5(f"{role}:{content}:{created_at}".encode()).hexdigest()[:12],
                16,
            ) % (1 << 63)
            client.upsert(
                self._collection,
                [
                    PointStruct(
                        id=point_id,
                        vector=vector,
                        payload={
                            "role": role,
                            "content": content,
                            "created_at": created_at,
                        },
                    )
                ],
            )
            log.info("Evento indexado en memoria semántica")
        except Exception as e:
            log.warning("Qdrant add falló: %s", e)

    def _umbral(self) -> float:
        """Similitud mínima para que un recuerdo entre en el contexto.

        Buscar SIEMPRE devuelve los más parecidos, aunque no vengan a cuento:
        con embeddings de verdad, «me gusta el fútbol» sacaba el coche y la
        hermana con 0,59. Eso no es memoria, es ruido que ocupa ventana (y
        dinero). El corte se puede fijar con SEMANTIC_MIN_SCORE; por defecto
        se calibra por motor.
        """
        crudo = str(getattr(Config, "SEMANTIC_MIN_SCORE", "") or "").strip()
        if crudo:
            try:
                return float(crudo)
            except ValueError:
                pass
        if self.motor == "gemini":
            return 0.62
        if self.motor == "ollama":
            return 0.60
        return 0.0

    def search(self, query: str, limit: int = 4) -> list[dict]:
        client = self._ensure()
        if not client:
            return []
        try:
            vector = self._embed(query)
            if not vector:
                return []
            hits = client.query_points(
                collection_name=self._collection,
                query=vector,
                limit=limit,
            ).points
            umbral = self._umbral()
            return [
                {
                    "content": p.payload.get("content"),
                    "role": p.payload.get("role"),
                    "score": round(float(p.score), 4),
                }
                for p in hits
                if float(p.score) >= umbral
            ]
        except Exception as e:
            log.warning("Qdrant search falló: %s", e)
            return []

    def recall_context(self, query: str, limit: int = 4) -> list[dict]:
        """Convierte resultados semánticos en turnos de chat reutilizables."""
        return [
            {"role": h.get("role", "user"), "content": h.get("content", "")}
            for h in self.search(query, limit)
            if h.get("content")
        ]

    def modo_operativo(self) -> str:
        """Cómo se recupera la memoria, dicho sin adornos.

        'semantico:gemini', 'semantico:ollama' o 'lexico'. Permite al panel y
        a los logs decir la verdad en vez de dejar adivinar.
        """
        self._resolver_motor()
        return self.modo if self.motor == "lexico" else f"{self.modo}:{self.motor}"

    def estado(self) -> dict:
        """Lo que se puede enseñar en el panel sin filtrar nada raro."""
        self._resolver_motor()
        return {
            "modo": self.modo,
            "operativo": self.modo_operativo(),
            "motor": self.motor,
            "dimensiones": self._dim,
            "coleccion": self._collection,
            "qdrant": bool(_HAS_QDRANT),
        }


semantic_memory = SemanticMemory()


def cerrar() -> None:
    """Cierra el índice semántico al apagar JARVIS (ver SemanticMemory.cerrar)."""
    semantic_memory.cerrar()


# Se registra para que el cierre ocurra antes de que Python apague el
# intérprete: si se deja para el destructor, qdrant-client revienta con
# «sys.meta_path is None» y el log parece un fallo.
atexit.register(cerrar)

"""La búsqueda web automática, sin depender de que DuckDuckGo responda.

Cubre justo lo que fallaba con «quién ganó el balón de oro ayer»:

  · la pregunta natural se convierte en una consulta con el año;
  · si DuckDuckGo no contesta (timeout), se prueba noticias igual;
  · las noticias de «ayer» se filtran por fecha, no cuela un año viejo;
  · la respuesta es un dato con fuente, no una lista de enlaces.

    python test_busqueda_web.py
"""

from __future__ import annotations

import datetime as dt
import sys
import time
from email.utils import format_datetime
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

import tools.web_tools as web

fallos: list = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


def _rss(items: list[tuple[str, dt.datetime, str]]) -> str:
    trozos = []
    for titulo, cuando, enlace in items:
        trozos.append(
            "<item><title><![CDATA[" + titulo + "]]></title>"
            "<link>" + enlace + "</link>"
            "<pubDate>" + format_datetime(cuando) + "</pubDate></item>"
        )
    return (
        "<?xml version='1.0'?><rss><channel><title>Prueba</title>"
        + "".join(trozos)
        + "</channel></rss>"
    )


def main_() -> int:
    print("BÚSQUEDA WEB · la pregunta se reformula y el respaldo responde")

    # --- 1. Pregunta natural -> consulta que el buscador entiende -------
    ahora = dt.datetime(2026, 10, 28, 12, 0, 0)
    casos = {
        "quién ganó el balón de oro ayer": "el balón de oro 2026",
        "¿Quién ganó el Balón de Oro ayer?": "el Balón de Oro 2026",
        "quién ganó el partido del Real Madrid anoche": "el partido del Real Madrid 2026",
        "a qué precio está el bitcoin hoy": "a qué precio está el bitcoin 2026",
        "quién ganó el balón de oro 2025": "el balón de oro 2025",
        "": "",
    }
    for pregunta, esperado in casos.items():
        obtenido = web.reformular_consulta(pregunta, ahora=ahora)
        comprobar(
            obtenido == esperado,
            f"{pregunta!r} -> {obtenido!r} (esperado {esperado!r})",
        )

    # --- 2. «ayer» acota la ventana de fechas --------------------------
    for texto, esperado in {
        "quién ganó el balón de oro ayer": 2,
        "lo de anteayer": 3,
        "el partido de anoche": 2,
        "quién ganó el balón de oro": 0,
    }.items():
        obtenido = web.dias_de_recencia(texto)
        comprobar(
            obtenido == esperado,
            f"{texto!r} mira {obtenido} día(s) atrás (esperado {esperado})",
        )

    # --- 3. Noticias filtradas por fecha -------------------------------
    ahora_real = dt.datetime.now(dt.UTC)
    rss = _rss(
        [
            (
                "Harry Kane gana el Balón de Oro 2026 - UEFA.com",
                ahora_real - dt.timedelta(hours=20),
                "https://news.google.com/rss/articles/reciente",
            ),
            (
                "Balón de Oro 2019: el repaso de siempre - Medio Viejo",
                ahora_real - dt.timedelta(days=10),
                "https://news.google.com/rss/articles/vieja",
            ),
        ]
    )
    original_fetch = web._simple_fetch

    def falso(url, timeout=20):
        if "html.duckduckgo.com" in url:
            raise TimeoutError("DDG no contesta (simulado)")
        if "news.google.com" in url:
            return rss
        if "wikipedia.org" in url:
            return '{"query":{"search":[]}}'
        raise AssertionError("URL inesperada: " + url)

    web._simple_fetch = falso
    try:
        noticias = web._google_news("balon de oro", dias=2)
        comprobar(
            len(noticias) == 1 and "2026" in noticias[0]["title"],
            f"con dias=2 solo entra la noticia de ayer ({len(noticias)})",
        )
        comprobar(
            noticias[0].get("medio") == "UEFA.com" and noticias[0].get("fecha"),
            "la noticia trae medio y fecha, no solo el titular",
        )

        # --- 3. Si DDG revienta, el respaldo busca igual ----------------
        consulta = f"consulta de prueba {time.time()}"
        respuesta = web.quick_web_search_handler({"query": consulta, "dias": 2})
        resultados = respuesta.get("results") or []
        comprobar(
            len(resultados) == 1 and resultados[0].get("fuente") == "noticias",
            f"un timeout de DDG ya no deja la búsqueda vacía "
            f"({len(resultados)} resultado/s)",
        )

        # --- 4. Respuesta directa, con fuente y fecha -------------------
        texto = web.respuesta_directa(resultados)
        comprobar(
            texto.startswith("Según UEFA.com (")
            and "Harry Kane gana el Balón de Oro 2026." in texto,
            f"contesta el dato y su fuente: {texto!r}",
        )
        comprobar("•" not in texto, "y no es una lista de enlaces")
    finally:
        web._simple_fetch = original_fetch

    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS:")
        for f in fallos:
            print(f"  · {f}")
        return 1
    print("LA BÚSQUEDA AUTOMÁTICA REFORMULA, RESPALDA Y CONTESTA.")
    return 0


if __name__ == "__main__":
    sys.exit(main_())

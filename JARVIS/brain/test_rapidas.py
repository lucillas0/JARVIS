"""Hora, fecha, cuentas y fútbol al instante. Sin red: la API deportiva va simulada."""

import re
import sys

from chat_handlers import rapidas

fallos = 0


def comprobar(ok: bool, texto: str) -> None:
    global fallos
    print(("  · OK  " if ok else "  · MAL ") + texto)
    fallos += 0 if ok else 1


def h(q):
    return rapidas.handle(q, None, None)


comprobar(bool(re.fullmatch(r"Son las \d\d:\d\d, señor\.", h("¿Qué hora es?") or "")), "hora")
comprobar(" de " in (h("qué día es hoy") or ""), "fecha")
comprobar(h("cuánto es 15 por 23") == "15 * 23 = 345", "15 por 23")
comprobar(h("calcula (3+4)*2,5") == "(3+4)*2.5 = 17.5", "paréntesis y coma decimal")
comprobar(h("cuánto es 7 entre 0") is None, "dividir por cero no se resuelve aquí")
comprobar(h("cuánto es __import__('os')") is None, "no ejecuta código")
comprobar(h("cuánto es 9**9**9") is None, "exponente enorme descartado")
comprobar("GB libres" in (h("¿Cuánto espacio libre tengo en el disco C?") or ""), "espacio en disco")
comprobar("Procesador:" in (h("¿qué procesador tiene este ordenador y cuánta memoria RAM?") or ""), "procesador")
comprobar("RAM:" in (h("cuánta RAM tengo") or ""), "memoria")
comprobar(h("cuánto espacio hay entre la Tierra y la Luna") is None, "no secuestra preguntas de cultura")
from patrones import _DOC_STATUS_RE  # noqa: E402

comprobar(not _DOC_STATUS_RE.search("¿cuántos archivos hay en la carpeta Descargas?"), "una carpeta del equipo no son apuntes")
comprobar(bool(_DOC_STATUS_RE.search("qué carpetas tienes")), "preguntar por los apuntes sigue funcionando")
comprobar(h("abre el bloc de notas") is None and h("el 3 de mayo") is None, "no secuestra otras frases")

# Fútbol con la API simulada
llamadas = []
rapidas._equipo = lambda n: ("1", "Real Madrid") if n == "real madrid" else None
rapidas._get = lambda ruta, **p: (
    {"events": [{"dateEvent": "2099-01-01", "strHomeTeam": "A", "strAwayTeam": "B",
                 "strTime": "20:00:00", "strLeague": "Liga"}]} if ruta == "eventsnext.php"
    else {"results": [{"dateEvent": "2020-01-01", "strHomeTeam": "Real Madrid", "strAwayTeam": "X",
                       "intHomeScore": "3", "intAwayScore": "1", "strLeague": "Liga"}]})
rapidas._web = lambda eq, t: llamadas.append(eq) or "WEB"
comprobar("A - B el 01/01" in (h("cuándo juega el madrid") or ""), "próximo partido de «el madrid»")
comprobar(h("cómo quedó el madrid") == "WEB", "dato viejo (2020) -> búsqueda web, no un marcador antiguo")
rapidas._get = lambda ruta, **p: (
    {"events": []} if ruta == "eventsnext.php" else
    {"results": [{"dateEvent": rapidas._dt.date.today().isoformat(), "strHomeTeam": "Real Madrid",
                  "strAwayTeam": "X", "intHomeScore": "3", "intAwayScore": "1", "strLeague": "Liga"}]})
comprobar((h("cómo quedó el madrid") or "").startswith("Real Madrid 3-1 X (Liga,"), "último resultado reciente")
comprobar(h("quién ganó el balón de oro") is None, "lo que no es un equipo sigue su camino")

print("\nRÁPIDAS OK" if not fallos else f"\n{fallos} FALLOS")
sys.exit(1 if fallos else 0)

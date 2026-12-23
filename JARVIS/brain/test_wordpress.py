"""WordPress sin red: config ausente, formas y errores con REST simulado.

python test_wordpress.py
"""

import sys
from pathlib import Path

BRAIN = Path(__file__).resolve().parent
sys.path.insert(0, str(BRAIN))

fallos = []


def comprobar(cond, texto):
    print(f"    {'· OK' if cond else 'FALLA'}  {texto}")
    if not cond:
        fallos.append(texto)
    return bool(cond)


class _Resp:
    def __init__(self, codigo, cuerpo):
        self.status_code = codigo
        self._cuerpo = cuerpo
        self.text = str(cuerpo)[:200]

    def json(self):
        if isinstance(self._cuerpo, Exception):
            raise self._cuerpo
        return self._cuerpo


def _fake_requests(respuestas):
    import types

    fake = types.ModuleType("requests")
    auth = types.ModuleType("requests.auth")

    class _Basic:
        def __init__(self, u, p):
            self.u, self.p = u, p

    auth.HTTPBasicAuth = _Basic
    llamadas = {}

    def request(method, url, **kw):
        llamadas["ultima"] = (method, url, kw)
        r = respuestas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    fake.request = request
    fake.auth = auth
    return fake, llamadas


if __name__ == "__main__":
    # El grueso vive en wordpress_casos para no importar requests de verdad.
    import os

    os.environ.pop("WORDPRESS_URL", None)
    os.environ.pop("WORDPRESS_USER", None)
    os.environ.pop("WORDPRESS_APP_PASSWORD", None)
    import config as _cfg

    _cfg.Config.WORDPRESS_URL = ""
    _cfg.Config.WORDPRESS_USER = ""
    _cfg.Config.WORDPRESS_APP_PASSWORD = ""

    from integrations import wordpress as w

    print("WORDPRESS · sin red no se rompe")
    r = w.info()
    comprobar(
        "error" in r and "WORDPRESS_URL" in r["error"],
        "sin config: error claro, no excepción",
    )
    comprobar(w._limpio("<p>Hola <b>mundo</b></p>") == "Hola mundo", "limpia HTML")
    p = w._resumen_post(
        {
            "id": 7,
            "title": {"rendered": "T"},
            "link": "http://x/7",
            "status": "draft",
            "date": "2026-10-27T10:00:00",
            "excerpt": {"rendered": "E"},
        }
    )
    comprobar(
        p["id"] == 7 and p["estado"] == "draft" and p["fecha"] == "2026-10-27",
        "resumen de post con forma",
    )
    comprobar(
        w.crear_post("", "")["error"].startswith("Sin título"), "crear vacío se rechaza"
    )

    # --- REST simulado ---
    import sys as _sys

    fake, llamadas = _fake_requests(
        [
            _Resp(200, {"name": "Mi web", "description": "d", "url": "http://x"}),
            _Resp(
                200,
                [
                    {
                        "id": 1,
                        "title": {"rendered": "Hola"},
                        "link": "http://x/1",
                        "status": "publish",
                        "date": "2026-01-01T00:00:00",
                        "excerpt": {"rendered": ""},
                    }
                ],
            ),
            _Resp(401, "no"),
            _Resp(404, "no"),
            ConnectionError("caído"),
        ]
    )
    _sys.modules["requests"] = fake
    _sys.modules["requests.auth"] = fake.auth
    _cfg.Config.WORDPRESS_URL = "http://x"
    _cfg.Config.WORDPRESS_USER = "yo"
    _cfg.Config.WORDPRESS_APP_PASSWORD = "abcd efgh"

    r = w.info()
    comprobar(r.get("sitio") == "Mi web", "info lee el JSON")
    r = w.listar_posts()
    comprobar(
        r.get("total") == 1 and r["posts"][0]["titulo"] == "Hola", "listar_posts mapea"
    )
    m, u, kw = llamadas["ultima"]
    comprobar(m == "GET" and u.endswith("/wp/v2/posts"), "ruta de posts correcta")
    comprobar("401" in w.leer_post(1)["error"], "401 dice credenciales")
    comprobar("404" in w.leer_post(1)["error"], "404 dice REST bloqueada")
    comprobar("No llego" in w.leer_post(1)["error"], "sin red se dice")
    del _sys.modules["requests"]
    del _sys.modules["requests.auth"]

    _cfg.Config.WORDPRESS_URL = ""
    print()
    if fallos:
        print(f"{len(fallos)} COMPROBACIONES FALLIDAS")
        sys.exit(1)
    print("WORDPRESS SIN RED: TODO CUADRA.")

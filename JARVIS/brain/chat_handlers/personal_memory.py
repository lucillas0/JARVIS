"""Maneja memoria personal: recuerda, prefiere, olvida.

Extraído de chat.py (líneas 366-409).
"""

from __future__ import annotations

import logging
import re
import unicodedata

log = logging.getLogger("brain.chat_handlers.personal_memory")

_RECORDAR = re.compile(
    r"^(?:jarvis[, ]+)?(?:(?:recuerda|memoriza|acu[eé]rdate de|guarda en tu memoria)\s+(?:que\s+)?|guarda que\s+)(.+)$",
    re.I,
)
_CONSULTAR = re.compile(
    r"^(?:jarvis[, ]+)?(?:qu[eé] recuerdas (?:sobre|de)|"
    r"(?:c[oó]mo se llama|cu[aá]l es el nombre de) mi)\s+(.+)$", re.I
)
_INVENTARIO = re.compile(r"^(?:jarvis[, ]+)?qu[eé] (?:recuerdas|sabes) (?:de|sobre) m[ií]$", re.I)


def es_peticion_de_guardado(texto: str) -> bool:
    return bool(_RECORDAR.fullmatch(texto.strip().strip("¿?¡!.")))


def _normalizado(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto.casefold()) if not unicodedata.combining(c))


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es sobre memoria personal, o None."""
    from memory import profile as _prof
    from memory import recuerdos

    pedido = _RECORDAR.fullmatch(cleaned)
    if pedido:
        from memory.manager import manager

        valido, motivo = manager().merece_recordarse(cleaned)
        if not valido:
            return f"No he guardado ese dato: {motivo}."
        guardado = recuerdos.recordar(pedido.group(1), origen="memoria_explícita")
        if guardado.get("ok"):
            return "Guardado en mi memoria local, señor."
        return f"No pude guardar el recuerdo: {guardado.get('motivo', 'error de almacenamiento')}."

    consulta = _CONSULTAR.fullmatch(cleaned)
    if consulta and not _INVENTARIO.fullmatch(cleaned):
        encontrados = recuerdos.recuperar(consulta.group(1), topes=3)
        if encontrados:
            return "Recuerdo esto, señor: " + "; ".join(r["contenido"].rstrip(".") for r in encontrados) + "."
        if cleaned.casefold().startswith(("qué recuerdas", "que recuerdas")):
            return "No encontré recuerdos guardados sobre ese tema, señor."

    _m_mem_match = re.search(
        r"\brecuerda que\b\s+(.+)$|\bprefiero\b\s+(.+)$"
        r"|\bmi\s+([\w \.\-áéíóúñü]{2,30}?)\s+es\s+(.+)$",
        cleaned,
        re.IGNORECASE,
    )
    if _m_mem_match:
        try:
            if _m_mem_match.group(1):
                _prof.add_note(_m_mem_match.group(1).strip())
                return "Anotado, señor. Mi memoria es buena; mi discreción, mejor."
            if _m_mem_match.group(2):
                _prof.add_pref(_m_mem_match.group(2).strip())
                return "Preferencia guardada, señor. Tomo nota de sus gustos."
            _prof.set_fact(
                "mi " + _m_mem_match.group(3).strip().lower(),
                _m_mem_match.group(4).strip(),
            )
            return "Dato archivado, señor."
        except Exception as e:
            return f"No pude apuntarlo, señor: {e}"
    if re.search(
        r"\b(qu[ée] recuerdas|qu[ée] sabes)\b[^.\n]{0,15}\b(de m[íi])\b",
        cleaned,
        re.IGNORECASE,
    ):
        try:
            _d = _prof._load()
            _bits = [f"{k}: {v}" for k, v in _d.get("facts", {}).items()]
            _bits += [f"prefiere {p}" for p in _d.get("prefs", [])]
            _bits += _d.get("notes", [])[-5:]
            _bits += [r["contenido"] for r in recuerdos.listar(estado=recuerdos.ACTIVO, limite=8)]
            if not _bits:
                return "Aún poco, señor: estamos empezando a conocernos."
            return "De usted sé esto, señor: " + "; ".join(_bits[:10]) + "."
        except Exception as e:
            return f"No pude mirar mi memoria, señor: {e}"
    _m_forget_match = re.search(r"\bolvida\b\s+(.+)$", cleaned, re.IGNORECASE)
    if _m_forget_match and "carpeta" not in cleaned.lower():
        try:
            fragmento = _m_forget_match.group(1)
            _n = _prof.forget_match(fragmento)
            tema = _normalizado(re.sub(r"^que\s+", "", fragmento, flags=re.I))
            for recuerdo in recuerdos.listar(estado=recuerdos.ACTIVO, limite=200):
                if tema in _normalizado(recuerdo["contenido"]):
                    _n += int(bool(recuerdos.olvidar(recuerdo["id"]).get("ok")))
            if _n:
                return f"Olvidados {_n} recuerdos, señor. Borrón y cuenta nueva."
            return "No encontré eso en mi memoria, señor."
        except Exception as e:
            return f"No pude olvidar, señor: {e}"

    return None

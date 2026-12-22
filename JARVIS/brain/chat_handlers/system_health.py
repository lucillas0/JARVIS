"""Maneja auditoría de seguridad, salud del PC, virus, updates, rendimiento, autocorrección.

Extraído de chat.py (líneas 534-911).
"""

from __future__ import annotations

import logging
import re
import threading

log = logging.getLogger("brain.chat_handlers.system_health")


def handle(cleaned: str, brain, emit) -> str | None:
    """Devuelve respuesta si el mensaje es sobre salud del sistema, o None."""
    # --- Auditoría de seguridad ---
    if re.search(
        r"\b(audita|auditor[íi]a)\b[^.\n]{0,20}\b(seguridad|sistema|red)\b|"
        r"\bpuertos abiertos\b|\bconexiones\b[^.\n]{0,15}\b(red|sospechosas?|externas?)\b|"
        r"\bprocesos sospechosos\b",
        cleaned,
        re.IGNORECASE,
    ):
        try:
            from tools.syshealth_tools import sec_audit_handler as _sa

            _s = _sa({})
        except Exception as e:
            return f"No pude auditar, señor: {e}"
        _ext = "; ".join(_s.get("external_established", [])[:8]) or "ninguna externa"
        _sp2 = "; ".join(_s.get("suspicious_procs", [])[:5]) or "ninguno raro"
        _lp = len(_s.get("listening", []))
        return (
            f"Auditoría lista, señor. {_lp} puertos a escucha. "
            f"Conexiones externas: {_ext}. Procesos sospechosos: {_sp2}. "
            f"Solo miro, no toco. De momento."
        )

    # --- Ficheros: descargar / mover ---
    _m_dl = re.search(r"\bdescarga\b[^.\n]{0,10}(https?://\S+)", cleaned, re.IGNORECASE)
    if _m_dl:
        try:
            from tools.auto_tools import download_file_handler as _dl

            _r = _dl({"url": _m_dl.group(1).rstrip(".,!?")})
            return (
                f"Descargado, señor: {_r.get('path', '')} "
                f"({_r.get('bytes', 0)} bytes). Botín asegurado."
            )
        except Exception as e:
            return f"No pude descargarlo, señor: {e}"
    _m_mv = re.search(
        r"\b(mueve|renombra|traslada)\b\s+(.+?)\s+\ba\s+(.+)$", cleaned, re.IGNORECASE
    )
    if _m_mv:
        try:
            from tools.auto_tools import move_file_handler as _mv

            _r = _mv({"src": _m_mv.group(2).strip(), "dst": _m_mv.group(3).strip()})
            return f"Movido, señor: a {_r.get('to', '')}. Orden en el caos."
        except Exception as e:
            return f"No pude moverlo, señor: {e}"

    # --- Salud del PC ---
    _m_syscheck = re.search(
        r"\b(revisa|revisi[óo]n|chequeo|chequea|mira si|comprueba)\b[^.\n]{0,25}"
        r"\b(mi\s+|el\s+)?(pc|equipo|ordenador|sistema|windows)\b[^.\n]{0,20}"
        r"\b(bien|errores|fallos|problemas|estado|completo|todo)\b|"
        r"\b(estado|chequeo|revisi[óo]n)\b[^.\n]{0,20}\b(del\s+)?(sistema|pc|equipo)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_syscheck:
        try:
            from tools.syshealth_tools import health_overview_handler as _hov

            _h = _hov({})
        except Exception as e:
            return f"No pude revisar el equipo, señor: {e}"
        _rt = "activada" if "True" in str(_h.get("defender", "")) else "a saber"
        _upd = str(_h.get("updates", "?")).strip()
        _ram = str(_h.get("ram", "?")).replace("free=", "").replace("total=", "de ")
        _errs = " ".join(str(_h.get("errors24h", "ninguno")).split())
        return (
            f"Revisado de arriba abajo, señor. Defender {_rt}, "
            f"updates pendientes: {_upd}. Discos: {_h.get('disks', '?')}. "
            f"RAM libre: {_ram}. Errores 24h: {_errs}. "
            "En general, respira. Con algún que otro ronquido, pero respira."
        )

    # --- Virus / malware ---
    _m_virus = re.search(
        r"\b(busca|hay|tienes|escanea|analiza|p[áa]same)\b[^.\n]{0,20}"
        r"\b(virus|malware|troyanos?|amenazas?|antivirus)\b|"
        r"\b(virus|malware)\b[^.\n]{0,20}\b(hay|tengo|tienes|escanea|analiza)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_virus:
        try:
            from tools.syshealth_tools import defender_threats_handler as _dth

            _t = _dth({})
        except Exception as e:
            return f"No pude consultar amenazas, señor: {e}"
        _th = (_t.get("threats") or "").strip()
        if _th and _th not in ("none", "") and not _th.startswith("ERR"):
            return (
                f"Malas noticias, señor: veo esto: {_th[:300]}. "
                "Lo pongo en cuarentena si me lo ordena."
            )

        def _scan_bg():
            try:
                from tools.syshealth_tools import defender_scan_handler as _dsc

                _dsc({"type": "quick"})
                _t2 = _dth({})
                _th2 = (_t2.get("threats") or "").strip()
                if _th2 and not _th2.startswith("ERR"):
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"Análisis completo, señor, y con hallazgos: {_th2[:300]}.",
                        }
                    )
                else:
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": "Análisis completo, señor: limpio como una patena.",
                        }
                    )
            except Exception as e:
                try:
                    emit(
                        {
                            "type": "assistant_reply",
                            "text": f"El análisis tropezó, señor: {e}",
                        }
                    )
                except Exception as _exc:
                    from errores import silenciado

                    silenciado(_exc, "chat_handlers.system_health.modulo")

        threading.Thread(target=_scan_bg, daemon=True, name="defender-scan").start()
        return (
            "Sin amenazas a la vista, señor. Lanzo un análisis rápido de "
            "Defender en segundo plano y le aviso al terminar. La paranoia, bien administrada, es una virtud."
        )

    # --- Cuarentena ---
    _m_quar = re.search(
        r"\b(pon|mete|manda|desinfecta|elimina|limpia)\b[^.\n]{0,25}"
        r"\b(virus|malware|troyanos?|amenazas?)\b[^.\n]{0,15}"
        r"\b(cuarentena|desinfecta|elimina)\b|"
        r"\b(cuarentena)\b[^.\n]{0,25}\b(virus|malware|amenazas?)\b|"
        r"\bdesinfecta\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_quar:
        try:
            from tools.syshealth_tools import defender_quarantine_handler as _dq

            _q = _dq({})
        except Exception as e:
            return f"No pude poner en cuarentena, señor: {e}"
        _found = _q.get("found") or []
        if not _found:
            return (
                "Nada que encerrar, señor: no hay amenazas detectadas. "
                "La cárcel de virus, vacía. Como debe ser."
            )
        _paths = "; ".join([(f.get("paths") or f.get("id")) for f in _found[:5]])
        if _q.get("purged") and not _q.get("remaining"):
            return (
                f"Encerrados, señor: {_paths[:300]}. "
                "Cuarentena completa. Que reflexionen sobre lo que han hecho."
            )
        return (
            f"Veo esto, señor: {_paths[:300]}. "
            f"Purgado: {'sí' if _q.get('purged') else 'a medias'}. "
            "Dígame si remato la faena."
        )

    # --- Actualizaciones ---
    _m_upd = re.search(
        r"\b(hay|tengo|tienes|lista|dime|mu[ée]strame?)\b[^.\n]{0,20}"
        r"\b(actualizaciones?|updates?)\b[^.\n]{0,20}\b(pendientes?|sin instalar|hay|tengo)?\b|"
        r"\b(actualizaciones?|updates?)\b[^.\n]{0,20}\b(pendientes?|sin instalar)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_upd:
        try:
            from tools.syshealth_tools import win_updates_handler as _wu

            _w = _wu({})
        except Exception as e:
            return f"No pude consultar updates, señor: {e}"
        _n = _w.get("count", 0)
        if not _n:
            return "Al día, señor. Ni un update pendiente. Casi sospechoso."
        _first = "; ".join((_w.get("updates", []) or [])[:4])
        return (
            f"{_n} pendientes, señor: {_first}" + ("…" if _n > 4 else "") + ". "
            "Si quiere, las instalamos (con su venia y un reinicio de por medio)."
        )

    # --- Rendimiento ---
    _m_perf = re.search(
        r"\b(rendimiento|c[óo]mo va|va lento|lento|optimiza|acelera|va mal|"
        r"qu[ée] le pasa)\b[^.\n]{0,25}\b(mi\s+|el\s+)?(pc|equipo|ordenador|windows|sistema)\b|"
        r"\b(pc|equipo)\b[^.\n]{0,20}\b(lento|va mal)\b",
        cleaned,
        re.IGNORECASE,
    )
    if _m_perf:
        try:
            from tools.syshealth_tools import perf_advisor_handler as _pa

            _p = _pa({})
        except Exception as e:
            return f"No pude medir el rendimiento, señor: {e}"
        _tips = "; ".join(_p.get("tips", []) or ["ninguno: va fino, señor"])
        _top = "; ".join(str(_p.get("top_cpu", "?")).split())
        _dsk = "; ".join(str(_p.get("disks", "?")).split())
        return (
            f"CPU {_p.get('cpu_avg', '?')}%, RAM al {_p.get('ram_pct', '?')}%. "
            f"Top: {_top}. Discos: {_dsk}. "
            f"Consejos: {_tips}"
        )

    # --- Autocorrección ---
    _m_appr = re.search(
        r"\b(apruebo|aprobar|aprueba|sí,? arregla|adelante|permiso concedido)\b"
        r"(?:\s+(E\d+))?",
        cleaned,
        re.IGNORECASE,
    )
    _m_deny = re.search(
        r"\b(deniego|denegar|denegado|no,? no lo arregles|no lo toques|permiso denegado)\b"
        r"(?:\s+(E\d+))?",
        cleaned,
        re.IGNORECASE,
    )
    if _m_appr or _m_deny:
        try:
            from memory import selfheal as _sh

            _iid = (_m_appr or _m_deny).group(2) or ""
            ok = _sh.resolve_approval(_iid, bool(_m_appr))
            if ok:
                return (
                    "Permiso registrado, señor: procedo con el arreglo."
                    if _m_appr
                    else "Entendido, señor: no toco nada."
                )
            return "No hay ningún arreglo pendiente, señor."
        except Exception as e:
            return f"No pude registrarlo, señor: {e}"
    if re.search(
        r"\b(arr[ée]glalo|arr[ée]glate|ponte a arreglarlo|repara eso|"
        r"solucionalo|soluciónalo|autocorr[íi]gete|sigue intent[áa]ndolo|"
        r"no pares hasta arreglarlo)\b",
        cleaned,
        re.IGNORECASE,
    ):
        try:
            from memory import selfheal as _sh

            _pend = [
                i
                for i in _sh.list_errors(50)
                if i.get("status") in ("pending", "escalated")
            ]
            _sh.fix_now()
            if _pend:
                return (
                    "Manos a la obra, señor: estoy arreglando "
                    f"{len(_pend)} asunto(s) pendiente(s) con OpenCode y no paro "
                    "hasta que funcione. Le aviso de cada avance."
                )
            return (
                "No veo nada pendiente, señor. Si algo falla, dígamelo "
                "o pulse: todo queda registrado y me pongo a ello."
            )
        except Exception as e:
            return f"No pude arrancar la reparación, señor: {e}"
    if re.search(
        r"\b(qu[ée] errores tienes|estado de salud|auto rep[áa]rate|"
        r"rev[íi]sate|chec?ueo de errores|informe de errores)\b",
        cleaned,
        re.IGNORECASE,
    ):
        try:
            from memory import selfheal as _sh

            _errs = _sh.list_errors(limit=6)
            if not _errs:
                return (
                    "Sin errores registrados, señor. Impecable, como siempre. "
                    "Bueno, casi siempre."
                )
            _bits = []
            for _e in _errs[-4:]:
                _bits.append(
                    f"{_e.get('source')}: {(_e.get('error') or '')[:80]} "
                    f"[{_e.get('status')}]"
                )
            return (
                "Mis achaques, señor: " + " | ".join(_bits) + ". "
                "El reparador ya está encima de los pendientes."
            )
        except Exception as e:
            return f"No pude mirar mis errores, señor: {e}"
    if re.search(
        r"\boptim[íi]zate\b|\boptimiza el sistema\b|\boptimizaci[óo]n completa\b",
        cleaned,
        re.IGNORECASE,
    ):
        try:
            from tools.syshealth_tools import auto_optimize_handler as _ao

            _r = _ao({})
            _o = _r.get("optimized", {})
            _bits = []
            if _o.get("db_mb") is not None:
                _bits.append(f"base {_o.get('db_mb')}MB")
            _rot = [k for k, v in _o.items() if v == "rotado"]
            _bits.append(f"logs {','.join(_rot) if _rot else 'en orden'}")
            if _o.get("temp"):
                _bits.append(f"temporales: {_o['temp']}")
            if _o.get("tts"):
                _bits.append("voz precalentada")
            return (
                f"Optimizado, señor: {'; '.join(_bits)}. "
                "Sin tocar nada clave, como ordenó."
            )
        except Exception as e:
            return f"No pude optimizarme, señor: {e}"

    return None

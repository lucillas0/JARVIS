"""El puente de WhatsApp: entra un mensaje, sale una respuesta.

POR QUE ESTE MODULO
-------------------
Estaba en `main.py`, en medio de miles de lineas, junto a la camara, al
microfono, a la memoria y al panel. Cada bloque era pequeno; juntarlos
todos hacia que tocar uno fuera arriesgado.

QUE HACE
--------
`POST /wa` recibe {message, sender, audio_b64, image_b64, voice_reply} y
contesta {ok, reply, audio_b64}. Procesa la nota de voz, la foto, el
"Buenos dias" de la rutina matutina y el texto normal.

PIDE TOKEN. Antes decia "Solo localhost" y no lo comprobaba: con el puerto
publicado en la LAN, cualquiera que llegara al puerto le podia pedir a
JARVIS que ejecutara herramientas (que son mas de 130, y algunas escriben
en disco y ejecutan cosas).
"""

from __future__ import annotations

import asyncio
import logging
import re

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("brain.wa")
router = APIRouter()

# El ritual de despertar. La misma expresion que usaba el chat, para que
# "Buenos dias" por WhatsApp lance la rutina igual que por la pantalla.
WAKE_UP_RE = re.compile(
    r"\b(buen[oa]s?\s+d[ií]as|despierta|despertar|wake\s*up|"
    r"levant(?:a|e)|rutina\b.{0,15}\b(mañana|despertar|buenos d[ií]as)|"
    r"protocolo\b.{0,15}\b(despertar|despertador|mañana|buenos d[ií]as))\b",
    re.IGNORECASE,
)


def _con_credencial(request) -> bool:
    """La peticion trae credencial: token, token en la URL o cookie."""
    from main import _exige_token, _exige_token_o_url, _sesion_valida

    return bool(
        _exige_token(request) or _exige_token_o_url(request) or _sesion_valida(request)
    )


@router.post("/wa")
async def wa_endpoint(request: Request, payload: dict):
    """Puente de WhatsApp (self-chat): procesa un mensaje y devuelve la reply
    en la respuesta HTTP, SIN difundirla al HUD/orbe.

    Entrada: {message?, sender, audio_b64? (ogg/opus nota de voz),
              image_b64? (foto), voice_reply? bool}
    Salida: {ok, reply, audio_b64? (ogg/opus o None)}
    """
    if not _con_credencial(request):
        return JSONResponse(
            {"ok": False, "error": "Falta el token de sesion."}, status_code=401
        )
    import base64 as _b64

    from main import brain, handle_user_message

    text = str(payload.get("message", "") or "").strip()
    sender = str(payload.get("sender", "") or "").strip()
    audio_b64 = str(payload.get("audio_b64", "") or "")
    image_b64 = str(payload.get("image_b64", "") or "")
    voice_reply = bool(payload.get("voice_reply", False))
    if not sender or (not text and not audio_b64 and not image_b64):
        return {
            "ok": False,
            "reason": "sender y (message|audio_b64|image_b64) requeridos",
        }

    heard_from_voice = False
    if audio_b64 and not text:
        try:
            from voice.wa_media import b64_to_bytes, transcribe_ogg

            text = transcribe_ogg(b64_to_bytes(audio_b64)) or ""
            heard_from_voice = True
        except Exception as e:
            log.debug("wa audio: %s", e)
        if not text:
            return {
                "ok": True,
                "reply": "Le oí, señor, pero no entendí el audio. Repítamelo.",
                "audio_b64": None,
                "heard": "voice",
            }

    # Ritual Despertar inline: narración completa como texto (sin runner).
    if text and WAKE_UP_RE.search(text):
        from routines import wake_up

        lines: list[str] = []

        def _collect(t: str):
            lines.append(t)

        await asyncio.to_thread(wake_up.run, lambda m: None, _collect, None, False)
        brain.emit(
            {"type": "action_status", "label": "Protocolo matutino", "state": "done"}
        )
        reply = "De inmediato, señor. Le preparo la mañana…\n" + "\n".join(lines)
        out_audio = None
        if voice_reply and reply:
            try:
                from voice.wa_media import synthesize_ogg

                out_audio = _b64.b64encode(synthesize_ogg(reply)).decode()
            except Exception as e:
                log.debug("wa tts: %s", e)
        return {
            "ok": True,
            "reply": reply,
            "audio_b64": out_audio,
            "heard": "voice" if heard_from_voice else "text",
        }

    if image_b64:
        try:
            from vision.analyzer import analyze_webcam_frame

            prompt = text or "Describe qué se ve en esta foto."
            reply = analyze_webcam_frame(image_b64, prompt)
            out_audio = None
            if voice_reply and reply:
                try:
                    from voice.wa_media import synthesize_ogg

                    out_audio = _b64.b64encode(synthesize_ogg(reply)).decode()
                except Exception as e:
                    log.debug("wa tts: %s", e)
            return {
                "ok": True,
                "reply": reply,
                "audio_b64": out_audio,
                "heard": "image",
            }
        except Exception as e:
            log.debug("wa image: %s", e)
            return {
                "ok": True,
                "reply": "No he podido ver la foto, señor. Envíemela de nuevo.",
                "audio_b64": None,
                "heard": "image",
            }

    reply = await asyncio.to_thread(handle_user_message, text, "whatsapp", None, False)
    out_audio = None
    if (voice_reply or heard_from_voice) and reply:
        try:
            from voice.wa_media import synthesize_ogg

            out_audio = _b64.b64encode(synthesize_ogg(reply)).decode()
        except Exception as e:
            log.debug("wa tts: %s", e)
    return {
        "ok": True,
        "reply": reply,
        "audio_b64": out_audio,
        "heard": "voice" if heard_from_voice else "text",
    }


def register(app) -> None:
    """Monta el puente de WhatsApp en el FastAPI existente."""
    app.include_router(router)
    log.info("Puente de WhatsApp montado en /wa")

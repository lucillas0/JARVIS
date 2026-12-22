"""El microfono del navegador: grabar, transcribir y contestar.

POR QUE ESTE MODULO
-------------------
Estaba en `main.py`, en medio de miles de lineas, junto a la camara, a
WhatsApp, a la memoria y al panel.

QUE HACE
--------
`GET /mic` es una pagina minima con un boton de grabar (para cuando el
navegador no tiene microfono, se puede usar el movil). `POST /mic_audio`
recibe el audio en base64, lo transcribe y contesta.

PIDE TOKEN, igual que `/wa`: transcribe y contesta, o sea que da control
del cerebro sin credencial no deberia poder.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

log = logging.getLogger("brain.voz")
router = APIRouter()

MIC_PAGE = r"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>JARVIS · Micrófono</title>
<style>body{background:#0b1020;color:#e8ecf8;font-family:Segoe UI,Arial;text-align:center;padding:40px}
button{font-size:22px;padding:14px 34px;border-radius:12px;border:0;cursor:pointer;background:#2f6fed;color:#fff}
button.rec{background:#c0392b}#out{margin:24px auto;max-width:640px;text-align:left;white-space:pre-wrap}</style>
</head><body><h2>JARVIS · Hablar por micrófono</h2>
<button id="b">🎙 Grabar</button><div id="out">Pulse Grabar, hable y pulse Detener.</div>
<audio id="replyAudio" controls hidden aria-label="Respuesta de voz de JARVIS"></audio>
<script>
let rec=null,chunks=[],stream=null;const b=document.getElementById('b'),out=document.getElementById('out'),audio=document.getElementById('replyAudio');
b.onclick=async()=>{
 if(rec&&rec.state==='recording'){rec.stop();b.textContent='🎙 Grabar';b.classList.remove('rec');return;}
 audio.pause();audio.hidden=true;audio.removeAttribute('src');
 try{stream=await navigator.mediaDevices.getUserMedia({audio:true});}catch(e){out.textContent='Sin acceso al micro: '+e;return;}
 chunks=[];rec=new MediaRecorder(stream);rec.ondataavailable=e=>{if(e.data.size)chunks.push(e.data);};
 rec.onstop=async()=>{
  stream.getTracks().forEach(t=>t.stop());
  const blob=new Blob(chunks,{type:rec.mimeType||'audio/webm'});
  const buf=await blob.arrayBuffer();
  let bin='';const bytes=new Uint8Array(buf);
  for(let i=0;i<bytes.length;i+=8192){bin+=String.fromCharCode.apply(null,bytes.subarray(i,i+8192));}
  out.textContent='Transcribiendo…';
  try{
   const r=await fetch('/mic_audio',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({audio_b64:btoa(bin),voz:true})});
   const j=await r.json();
   out.textContent='Usted: '+(j.text||'(nada)')+'\n\nJARVIS: '+(j.reply||'(sin respuesta)');
   if(j.reply_audio){audio.src='data:audio/wav;base64,'+j.reply_audio;audio.hidden=false;audio.play().catch(()=>{});}
  }catch(e){out.textContent='Error: '+e;}
 };
 rec.start();b.textContent='⏹ Detener';b.classList.add('rec');
 setTimeout(()=>{if(rec&&rec.state==='recording')rec.stop();},15000);
};
</script></body></html>"""


def _con_credencial(request) -> bool:
    """La peticion trae credencial: token, token en la URL o cookie."""
    from main import _exige_token, _exige_token_o_url, _sesion_valida

    return bool(
        _exige_token(request) or _exige_token_o_url(request) or _sesion_valida(request)
    )


@router.get("/mic")
async def mic_page():
    return HTMLResponse(MIC_PAGE)


@router.post("/mic_audio")
async def mic_audio(request: Request, payload: dict):
    """Audio del navegador (webm/opus base64) -> texto -> respuesta.
    Entrada: {audio_b64}. Salida: {ok, text, reply}.
    """
    if not _con_credencial(request):
        return JSONResponse(
            {"ok": False, "error": "Falta el token de sesion."}, status_code=401
        )
    import base64 as _b64

    from main import brain, handle_user_message

    raw = str(payload.get("audio_b64", "") or "")
    if not raw:
        return {"ok": False, "reason": "audio_b64 requerido"}
    try:
        data = _b64.b64decode(raw)
    except Exception:
        return {"ok": False, "reason": "base64 inválido"}
    try:
        from voice.stt import transcribe_bytes

        text = await asyncio.to_thread(transcribe_bytes, data)
    except Exception as e:
        log.debug("mic stt: %s", e)
        text = ""
    if not (text or "").strip():
        return {"ok": True, "text": "", "reply": "No le oí, señor. Repítamelo."}
    if payload.get("solo_transcribir") is True:
        return {"ok": True, "text": text}
    reply = await asyncio.to_thread(handle_user_message, text, "voice", None, False)
    try:
        brain.emit({"type": "assistant_reply", "text": reply})
    except Exception as _exc:
        from errores import silenciado

        silenciado(_exc, "routes_voz.py.modulo")
    result = {"ok": True, "text": text, "reply": reply}
    if payload.get("voz") is True and reply:
        try:
            from voice.tts import synthesize_wav

            wav = await asyncio.to_thread(synthesize_wav, reply[:4000])
            if wav:
                result["reply_audio"] = _b64.b64encode(wav).decode("ascii")
        except Exception as exc:
            log.warning("No se pudo generar la voz para /mic: %s", exc)
    return result


def register(app) -> None:
    """Monta las rutas del microfono en el FastAPI existente."""
    app.include_router(router)
    log.info("Rutas del microfono montadas en /mic")

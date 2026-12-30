"""
TTS Fala - Texto para Fala, gratuito, offline e sem limite de caracteres.
Motor principal: Kokoro TTS (neural, local, qualidade maxima).
Motor secundario: Piper TTS. Sem API de terceiros, sem nuvem.
"""
import os
import io
import glob
import re
import time
import uuid
import wave
import threading
import subprocess
import tempfile

from flask import Flask, request, jsonify, send_file, render_template

BASE = os.path.dirname(os.path.abspath(__file__))
PIPER_EXE = os.path.join(BASE, "piper", "piper", "piper.exe")
VOICES_DIR = os.path.join(BASE, "voices")
KOKORO_DIR = os.path.join(BASE, "kokoro")
KOKORO_MODEL = os.path.join(KOKORO_DIR, "kokoro-v1.0.onnx")
KOKORO_VOICES = os.path.join(KOKORO_DIR, "voices-v1.0.bin")

# Vozes PT-BR do Kokoro (muito mais naturais que as do Piper)
KOKORO_VOICE_NAMES = {
    "kokoro:dora": "pf_dora",
    "kokoro:alex": "pm_alex",
    "kokoro:santa": "pm_santa",
}

app = Flask(__name__)

_kokoro = None
_kokoro_lock = threading.Lock()


def piper_available():
    return os.path.exists(PIPER_EXE)


def kokoro_available():
    return os.path.exists(KOKORO_MODEL) and os.path.exists(KOKORO_VOICES)


def get_kokoro():
    """Carrega o Kokoro uma unica vez (leva alguns segundos)."""
    global _kokoro
    with _kokoro_lock:
        if _kokoro is None:
            from kokoro_onnx import Kokoro
            _kokoro = Kokoro(KOKORO_MODEL, KOKORO_VOICES)
        return _kokoro


def list_voices():
    """Vozes disponiveis: Kokoro primeiro (melhor qualidade), depois Piper."""
    voices = []
    if kokoro_available():
        voices += [
            {"id": "kokoro:dora", "label": "Dora (feminina) - Kokoro, mais natural"},
            {"id": "kokoro:alex", "label": "Alex (masculina) - Kokoro, mais natural"},
            {"id": "kokoro:santa", "label": "Santa (masculina) - Kokoro, mais natural"},
        ]
    for onnx in sorted(glob.glob(os.path.join(VOICES_DIR, "*.onnx"))):
        name = os.path.splitext(os.path.basename(onnx))[0]
        voices.append({"id": name, "label": f"{name.replace('_', ' ')} (Piper)"})
    return voices


def voice_path(voice_id):
    """Valida e devolve o caminho do modelo, evitando path traversal."""
    if not voice_id:
        return None
    safe = os.path.basename(voice_id)
    path = os.path.join(VOICES_DIR, f"{safe}.onnx")
    return path if os.path.exists(path) else None


def piper_voice_ids():
    return [v["id"] for v in list_voices() if not v["id"].startswith("kokoro:")]


def resolve_engine(voice_id):
    """Escolhe o motor com base na voz pedida (ou na melhor disponivel)."""
    if not voice_id:
        if kokoro_available():
            return "kokoro"
        if piper_voice_ids():
            return "piper"
        return "sapi"
    if voice_id.startswith("kokoro:"):
        if kokoro_available():
            return "kokoro"
        if piper_voice_ids():
            return "piper"
        return "sapi"
    if piper_available() and voice_path(voice_id):
        return "piper"
    if kokoro_available():
        return "kokoro"
    if piper_voice_ids():
        return "piper"
    return "sapi"


def samples_to_wav(samples, sample_rate):
    """Converte float32 (-1..1) em bytes WAV PCM 16-bit mono."""
    import numpy as np
    pcm = np.clip(np.asarray(samples), -1.0, 1.0)
    pcm = (pcm * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def synth_kokoro(text, voice_name, speed):
    """Sintetiza com Kokoro. speed: 0.5 (lento) .. 2.0 (rapido)."""
    kokoro = get_kokoro()
    samples, sample_rate = kokoro.create(
        text, voice=voice_name, speed=speed, lang="pt-br"
    )
    return samples_to_wav(samples, sample_rate)


def synth_piper(text, model, length_scale):
    """Sintetiza com Piper. length_scale > 1 = mais lento; < 1 = mais rapido."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        out_path = tmp.name
    try:
        proc = subprocess.run(
            [
                PIPER_EXE,
                "--model", model,
                "--output_file", out_path,
                "--length_scale", str(length_scale),
                "--sentence_silence", "0.3",
            ],
            input=text.encode("utf-8"),
            capture_output=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", "ignore"))
        with open(out_path, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(out_path):
            os.remove(out_path)


def synth_pyttsx3(text, rate):
    """Fallback offline usando as vozes do Windows (SAPI5)."""
    import pyttsx3
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        out_path = tmp.name
    try:
        engine = pyttsx3.init()
        engine.setProperty("rate", rate)
        # tenta achar uma voz PT-BR instalada no Windows
        for v in engine.getProperty("voices"):
            if "brazil" in v.name.lower() or "portug" in v.name.lower():
                engine.setProperty("voice", v.id)
                break
        engine.save_to_file(text, out_path)
        engine.runAndWait()
        with open(out_path, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(out_path):
            os.remove(out_path)


CHUNK_CHARS = 300
JOB_TTL = 600
JOBS = {}
JOBS_LOCK = threading.Lock()


def split_chunks(text, size=CHUNK_CHARS):
    """Divide o texto em partes (preferindo fim de frase) para gerar progresso."""
    text = text.strip()
    if not text:
        return [""]
    parts = [p for p in re.split(r"(?<=[.!?;:\n])\s+", text) if p.strip()]
    if not parts:
        parts = [text]
    chunks, cur = [], ""
    for p in parts:
        if cur and len(cur) + 1 + len(p) > size:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}" if cur else p
    while cur and len(cur) > size * 2:
        chunks.append(cur[:size])
        cur = cur[size:]
    if cur:
        chunks.append(cur)
    return chunks or [text]


def merge_wavs(wavs, gap=0.25):
    """Junta WAVs (mesma taxa/canais) em um unico WAV, com silencio entre partes."""
    params = None
    frames = b""
    for i, data in enumerate(wavs):
        with wave.open(io.BytesIO(data), "rb") as w:
            p = (w.getframerate(), w.getnchannels(), w.getsampwidth())
            if params is None:
                params = p
            elif p != params:
                raise RuntimeError("Partes com formatos diferentes.")
            frames += w.readframes(w.getnframes())
        if i < len(wavs) - 1 and gap > 0:
            frames += b"\x00" * int(params[0] * params[1] * params[2] * gap)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(params[1])
        w.setsampwidth(params[2])
        w.setframerate(params[0])
        w.writeframes(frames)
    return buf.getvalue()


def synth_chunk(engine, text, voice, speed):
    """Sintetiza um pedaco do texto com o motor escolhido."""
    if engine == "kokoro":
        voice_id = voice or "kokoro:dora"
        kokoro_name = KOKORO_VOICE_NAMES.get(voice_id, "pf_dora")
        return synth_kokoro(text, kokoro_name, speed)
    if engine == "piper":
        ids = piper_voice_ids()
        model = voice_path(voice) or (voice_path(ids[0]) if ids else None)
        if not model:
            raise RuntimeError("Nenhuma voz encontrada. Rode setup_piper.py.")
        return synth_piper(text, model, round(1.0 / speed, 3))
    return synth_pyttsx3(text, int(200 * speed))


def _run_job(job_id, text, voice, speed):
    """Sintetiza o texto em partes e atualiza o progresso do job."""
    job = JOBS.get(job_id)
    if not job:
        return
    try:
        engine = resolve_engine(voice or "")
        chunks = split_chunks(text)
        total = len(chunks)
        job["total"] = total
        wavs = []
        for i, chunk in enumerate(chunks):
            job["stage"] = (
                f"Gerando parte {i + 1} de {total}..." if total > 1
                else "Gerando áudio..."
            )
            wavs.append(synth_chunk(engine, chunk, voice, speed))
            job["progress"] = int((i + 1) * 100 / total)
        job["audio"] = merge_wavs(wavs) if len(wavs) > 1 else wavs[0]
        job["stage"] = "Concluído"
        job["progress"] = 100
        job["status"] = "done"
    except Exception as e:
        job["stage"] = "Erro"
        job["error"] = str(e)
        job["status"] = "error"


def _purge_jobs():
    now = time.time()
    for key in [k for k, v in JOBS.items() if now - v["created"] > JOB_TTL]:
        JOBS.pop(key, None)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/voices")
def api_voices():
    return jsonify({
        "kokoro": kokoro_available(),
        "piper": piper_available(),
        "voices": list_voices(),
    })


@app.route("/api/preview/<path:voice_id>")
def api_preview(voice_id):
    text = "Olá, eu sou uma voz do TTS Fala. Prazer em conhecer você!"
    try:
        if voice_id.startswith("kokoro:"):
            kokoro_name = KOKORO_VOICE_NAMES.get(voice_id)
            if kokoro_name is None:
                return jsonify({"error": "Voz não encontrada."}), 404
            audio = synth_kokoro(text, kokoro_name, 1.0)
        else:
            model = voice_path(voice_id)
            if not model:
                return jsonify({"error": "Voz não encontrada."}), 404
            audio = synth_piper(text, model, 1.0)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return send_file(io.BytesIO(audio), mimetype="audio/wav")


@app.route("/api/synthesize", methods=["POST"])
def api_synthesize():
    data = request.get_json(force=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"error": "Texto vazio."}), 400

    # speed 0.5 (lento) .. 2.0 (rapido) vindo do slider
    try:
        speed = float(data.get("speed", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    speed = max(0.5, min(2.0, speed))

    try:
        engine = resolve_engine(data.get("voice") or "")
        audio = synth_chunk(engine, text, data.get("voice"), speed)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return send_file(
        io.BytesIO(audio),
        mimetype="audio/wav",
        as_attachment=False,
        download_name="fala.wav",
    )


@app.route("/api/jobs", methods=["POST"])
def api_job_create():
    data = request.get_json(force=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"error": "Texto vazio."}), 400
    try:
        speed = float(data.get("speed", 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    speed = max(0.5, min(2.0, speed))

    job_id = uuid.uuid4().hex
    with JOBS_LOCK:
        _purge_jobs()
        JOBS[job_id] = {
            "status": "running",
            "progress": 0,
            "total": 1,
            "stage": "Preparando...",
            "error": None,
            "audio": None,
            "created": time.time(),
        }
    voice = data.get("voice") or ""
    threading.Thread(
        target=_run_job, args=(job_id, text, voice, speed), daemon=True
    ).start()
    return jsonify({"id": job_id})


@app.route("/api/jobs/<job_id>")
def api_job_status(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Job não encontrado."}), 404
    return jsonify({
        "status": job["status"],
        "progress": job["progress"],
        "total": job["total"],
        "stage": job["stage"],
        "error": job["error"],
    })


@app.route("/api/jobs/<job_id>/audio")
def api_job_audio(job_id):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Job não encontrado."}), 404
    if job["status"] != "done" or not job["audio"]:
        return jsonify({"error": "Áudio ainda não pronto."}), 409
    return send_file(
        io.BytesIO(job["audio"]),
        mimetype="audio/wav",
        as_attachment=False,
        download_name="fala.wav",
    )


if __name__ == "__main__":
    if kokoro_available():
        engine = "Kokoro (neural PT-BR, qualidade maxima)"
    elif piper_available():
        engine = "Piper (neural PT-BR)"
    else:
        engine = "pyttsx3 (Windows SAPI)"
    print(f"\n  TTS Fala rodando com: {engine}")
    print("  Abra:  http://127.0.0.1:5000\n")
    # pre-carrega o modelo Kokoro em segundo plano (a primeira fala fica rapida)
    threading.Thread(target=lambda: get_kokoro() if kokoro_available() else None,
                     daemon=True).start()
    app.run(host="127.0.0.1", port=5000, debug=False)

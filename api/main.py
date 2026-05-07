from fastapi import FastAPI, HTTPException, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import os, sys, uuid, json, asyncio, torch, shutil
from concurrent.futures import ThreadPoolExecutor

# ─── Job store for async lipsync ───
_jobs: dict = {}          # job_id → {"status","file","url","error"}
_lipsync_executor = ThreadPoolExecutor(max_workers=1)  # 1 GPU task at a time

# Ensure custom packages are importable
OPENVOICE_PATH = "/mnt/g/ClaudeCode/OpenVoice"
LATENTSYNC_PATH = "/mnt/g/ClaudeCode/LatentSync"
for p in [OPENVOICE_PATH, LATENTSYNC_PATH]:
    if p not in sys.path:
        sys.path.insert(0, p)

app = FastAPI(title="VideoEngine API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

OUTPUT_DIR = "/mnt/g/ClaudeCode/api/outputs"
PROCESSED_DIR = "/mnt/g/ClaudeCode/api/processed"
EXAMPLES_DIR = "/mnt/g/ClaudeCode/SadTalker/examples"
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(PROCESSED_DIR, exist_ok=True)

# Static file serving
app.mount("/outputs", StaticFiles(directory=OUTPUT_DIR), name="outputs")
app.mount("/examples", StaticFiles(directory=EXAMPLES_DIR), name="examples")

# ─── OpenVoice v2 singletons (lazy-loaded on first TTS request) ───
_ov_device = None
_ov_converter = None
_ov_target_se = None
_ov_tts_model = None
_ov_source_se = None
_ov_se_extractor = None


def _ensure_openvoice():
    global _ov_device, _ov_converter, _ov_target_se, _ov_tts_model, _ov_source_se, _ov_se_extractor
    if _ov_converter is not None:
        return

    from openvoice.api import ToneColorConverter
    from openvoice import se_extractor
    from melo.api import TTS
    _ov_se_extractor = se_extractor

    ckpt_converter = os.path.join(OPENVOICE_PATH, "checkpoints_v2/checkpoints_v2/converter")
    _ov_device = "cuda:0" if torch.cuda.is_available() else "cpu"

    _ov_converter = ToneColorConverter(f"{ckpt_converter}/config.json", device=_ov_device)
    _ov_converter.load_ckpt(f"{ckpt_converter}/checkpoint.pth")

    ref_speaker = os.path.join(OPENVOICE_PATH, "resources/example_reference.mp3")
    # vad=True uses lightweight silero VAD instead of loading full Whisper
    _ov_target_se, _ = se_extractor.get_se(
        ref_speaker, _ov_converter, target_dir=PROCESSED_DIR, vad=True
    )

    _ov_tts_model = TTS(language="ZH", device=_ov_device)
    speaker_ids = list(_ov_tts_model.hps.data.spk2id.keys())
    # e.g. 'ZH' → 'zh' which maps to checkpoints_v2/base_speakers/ses/zh.pth
    speaker_key = speaker_ids[0].lower().replace("_", "-")
    _ov_source_se = torch.load(
        os.path.join(OPENVOICE_PATH, f"checkpoints_v2/checkpoints_v2/base_speakers/ses/{speaker_key}.pth"),
        map_location=_ov_device,
    )

    print(f"[OpenVoice] Initialized on {_ov_device}, ZH speaker key: {speaker_key}")


class TTSRequest(BaseModel):
    text: str
    speaker: str = "default"
    language: str = "ZH"
    reference: str | None = None  # path to uploaded reference audio for voice cloning


class LipsyncRequest(BaseModel):
    audio: str
    image: str
    preprocess: str = "crop"  # crop | full | resize | extcrop | extfull
    expression_scale: float = 0.8


class EnhanceRequest(BaseModel):
    video: str


# ─── Health ───

@app.get("/health")
async def health():
    return {"status": "ok"}


# ─── TTS (OpenVoice V2) ───

def _run_tts(text: str, reference: str | None = None) -> str:
    """Blocking TTS synthesis — runs in a thread executor."""
    _ensure_openvoice()

    if reference and os.path.exists(reference):
        target_se, _ = _ov_se_extractor.get_se(
            reference, _ov_converter, target_dir=PROCESSED_DIR, vad=True
        )
    else:
        target_se = _ov_target_se

    src_path = os.path.join(OUTPUT_DIR, f"tts_base_{uuid.uuid4().hex[:8]}.wav")
    out_path = os.path.join(OUTPUT_DIR, f"tts_{uuid.uuid4().hex[:8]}.wav")

    speaker_id = list(_ov_tts_model.hps.data.spk2id.values())[0]
    _ov_tts_model.tts_to_file(text, speaker_id, src_path, speed=1.0)

    _ov_converter.convert(
        audio_src_path=src_path,
        src_se=_ov_source_se,
        tgt_se=target_se,
        output_path=out_path,
        message="@OpenVoice",
    )

    if os.path.exists(src_path):
        os.remove(src_path)

    if not os.path.exists(out_path):
        raise RuntimeError("TTS produced no output file")

    return out_path


@app.post("/tts")
async def text_to_speech(req: TTSRequest):
    try:
        loop = asyncio.get_event_loop()
        out_path = await loop.run_in_executor(None, _run_tts, req.text, req.reference)
        filename = os.path.basename(out_path)
        return {"status": "ok", "file": out_path, "url": f"/outputs/{filename}"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ─── Lipsync (SadTalker — async job queue) ───
SADTALKER_DIR = "/mnt/g/ClaudeCode/SadTalker"


def _run_lipsync_job(job_id: str, audio: str, image: str, preprocess: str, expression_scale: float = 0.8):
    """Blocking worker — runs in thread executor."""
    _jobs[job_id] = {"status": "running"}
    try:
        result_dir = os.path.join(OUTPUT_DIR, f"sadtalker_{uuid.uuid4().hex[:8]}")
        os.makedirs(result_dir, exist_ok=True)

        cmd = [
            sys.executable, os.path.join(SADTALKER_DIR, "inference.py"),
            "--driven_audio", audio,
            "--source_image", image,
            "--result_dir", result_dir,
            "--checkpoint_dir", os.path.join(SADTALKER_DIR, "checkpoints"),
            "--still",
            "--expression_scale", str(expression_scale),
            "--preprocess", preprocess,
        ]

        import subprocess
        proc = subprocess.run(
            cmd, cwd=SADTALKER_DIR,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=300,
        )

        if proc.returncode != 0:
            _jobs[job_id] = {"status": "error", "error": proc.stderr.decode()[-1500:]}
            return

        generated = sorted(
            [f for f in os.listdir(result_dir) if f.endswith(".mp4")],
            key=lambda f: os.path.getmtime(os.path.join(result_dir, f)),
            reverse=True,
        )
        if not generated:
            _jobs[job_id] = {"status": "error", "error": "No MP4 found"}
            return

        out_mp4 = os.path.join(OUTPUT_DIR, f"lipsync_{uuid.uuid4().hex[:8]}.mp4")
        shutil.copy2(os.path.join(result_dir, generated[0]), out_mp4)
        filename = os.path.basename(out_mp4)
        _jobs[job_id] = {"status": "done", "file": out_mp4, "url": f"/outputs/{filename}"}
    except Exception as e:
        _jobs[job_id] = {"status": "error", "error": str(e)}


@app.post("/lipsync")
async def lipsync(req: LipsyncRequest):
    if not os.path.exists(req.image):
        raise HTTPException(400, f"Image not found: {req.image}")
    if not os.path.exists(req.audio):
        raise HTTPException(400, f"Audio not found: {req.audio}")

    job_id = uuid.uuid4().hex[:12]
    _jobs[job_id] = {"status": "pending"}
    loop = asyncio.get_event_loop()
    loop.run_in_executor(
        _lipsync_executor, _run_lipsync_job,
        job_id, req.audio, req.image, req.preprocess, req.expression_scale,
    )
    return {"status": "pending", "job_id": job_id}


@app.get("/lipsync/{job_id}")
async def lipsync_status(job_id: str):
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, f"Job not found: {job_id}")
    return job


# ─── Upload (image for lipsync) ───

@app.post("/upload_audio")
async def upload_audio(file: UploadFile = File(...)):
    ext = os.path.splitext(file.filename or "audio.wav")[1] or ".wav"
    dest = os.path.join(OUTPUT_DIR, f"ref_{uuid.uuid4().hex[:8]}{ext}")
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    filename = os.path.basename(dest)
    return {"status": "ok", "file": dest, "url": f"/outputs/{filename}"}


@app.post("/upload")
async def upload_image(file: UploadFile = File(...)):
    ext = os.path.splitext(file.filename or "image.png")[1] or ".png"
    dest = os.path.join(OUTPUT_DIR, f"upload_{uuid.uuid4().hex[:8]}{ext}")
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)
    filename = os.path.basename(dest)
    return {"status": "ok", "file": dest, "url": f"/outputs/{filename}"}


# ─── Example images list ───

@app.get("/presets")
async def list_example_images():
    src_dir = os.path.join(EXAMPLES_DIR, "source_image")
    images = []
    for fname in sorted(os.listdir(src_dir)):
        if fname.lower().endswith((".png", ".jpg", ".jpeg")):
            name = fname.rsplit(".", 1)[0].replace("_", " ").title()
            images.append({
                "name": name,
                "file": os.path.join(src_dir, fname),
                "url": f"/examples/source_image/{fname}",
            })
    return {"images": images[:8]}


# ─── Enhance (Real-ESRGAN) ───

@app.post("/enhance")
async def enhance(req: EnhanceRequest):
    return {
        "status": "ok",
        "output": req.video,
        "message": "Enhancement placeholder"
    }


# ─── Tags (for frontend) ───

TAGS = {
    "style": ["cinematic", "anime", "documentary", "music-video", "vlog", "tutorial", "drama", "commercial"],
    "scene": ["indoor", "outdoor", "studio", "nature", "city", "interview", "stage"],
    "action": ["talking", "walking", "presenting", "singing", "reacting", "explaining"],
    "tone": ["professional", "casual", "emotional", "energetic", "calm", "serious", "humorous"],
    "camera": ["close-up", "medium-shot", "wide-shot", "tracking", "static", "handheld"],
    "lighting": ["natural", "dramatic", "soft", "bright", "dim", "neon", "studio-lighting"],
}


@app.get("/prompt/tags")
async def prompt_tags():
    return TAGS


@app.post("/prompt/generate")
async def prompt_generate(data: dict):
    keywords = data.get("keywords", "")
    return {
        "status": "ok",
        "prompt": f"Generate a {keywords} video with a professional presenter.",
        "negative_prompt": "blurry, low quality, distorted audio, artifacts"
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=True)

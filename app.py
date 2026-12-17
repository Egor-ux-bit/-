import os
import json
import wave
import random
from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

app = FastAPI()
templates = Jinja2Templates(directory="templates")

DATA_DIR = "voice_data"
os.makedirs(DATA_DIR, exist_ok=True)

def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host or "127.0.0.1"

def get_user_dir(ip: str) -> str:
    safe_ip = ip.replace(":", "_").replace(".", "_")
    path = os.path.join(DATA_DIR, safe_ip)
    os.makedirs(path, exist_ok=True)
    return path

def load_user_meta(ip: str) -> dict:
    user_dir = get_user_dir(ip)
    meta_path = os.path.join(user_dir, "meta.json")
    if os.path.exists(meta_path):
        with open(meta_path, "r", encoding="utf-8") as f:
            return json.load(f)
    meta = {
        "username": f"User_{ip}",
        "active_voice": "voice_1",
        "voices": {
            "voice_1": {"name": "Голос 1", "letters": []},
            "voice_2": {"name": "Голос 2", "letters": []}
        }
    }
    save_user_meta(ip, meta)
    return meta

def save_user_meta(ip: str, meta: dict):
    user_dir = get_user_dir(ip)
    meta_path = os.path.join(user_dir, "meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    ip = get_client_ip(request)
    meta = load_user_meta(ip)
    return templates.TemplateResponse("index.html", {"request": request, "ip": ip, "meta": meta})

@app.get("/api/state")
async def get_state(request: Request):
    ip = get_client_ip(request)
    return load_user_meta(ip)

@app.post("/api/upload_letter")
async def upload_letter(
    request: Request,
    letter: str = Form(...),
    voice_id: str = Form(...),
    audio: UploadFile = File(...)
):
    ip = get_client_ip(request)
    meta = load_user_meta(ip)
    user_dir = get_user_dir(ip)
    
    voice_dir = os.path.join(user_dir, voice_id)
    os.makedirs(voice_dir, exist_ok=True)
    
    file_path = os.path.join(voice_dir, f"{letter.upper()}.wav")
    content = await audio.read()
    with open(file_path, "wb") as f:
        f.write(content)
        
    if letter.upper() not in meta["voices"][voice_id]["letters"]:
        meta["voices"][voice_id]["letters"].append(letter.upper())
        save_user_meta(ip, meta)
        
    return {"status": "ok", "meta": meta}

class RenameRequest(BaseModel):
    voice_id: str
    new_name: str

@app.post("/api/rename_voice")
async def rename_voice(request: Request, data: RenameRequest):
    ip = get_client_ip(request)
    meta = load_user_meta(ip)
    if data.voice_id in meta["voices"]:
        meta["voices"][data.voice_id]["name"] = data.new_name.strip() or "Без названия"
        save_user_meta(ip, meta)
    return {"status": "ok", "meta": meta}

class SynthesizeRequest(BaseModel):
    text: str
    voice_id: str

@app.post("/api/synthesize")
async def synthesize(request: Request, data: SynthesizeRequest):
    ip = get_client_ip(request)
    user_dir = get_user_dir(ip)
    voice_dir = os.path.join(user_dir, data.voice_id)
    output_path = os.path.join(user_dir, "output.wav")
    
    text = data.text.upper()
    frames = []
    params = None
    
    for char in text:
        if char == " ":
            # Добавляем короткую тишину между словами (0.15 сек)
            if params:
                silence_frames = int(params.framerate * 0.15) * params.sampwidth * params.nchannels
                frames.append(b'\x00' * silence_frames)
            continue
            
        char_file = os.path.join(voice_dir, f"{char}.wav")
        if os.path.exists(char_file):
            try:
                with wave.open(char_file, 'rb') as wf:
                    if not params:
                        params = wf.getparams()
                    frames.append(wf.readframes(wf.getnframes()))
            except Exception:
                continue

    if not frames or not params:
        return JSONResponse(status_code=400, content={"error": "Нет записанных букв для этого текста. Запишите хотя бы гласные и согласные из фразы."})

    with wave.open(output_path, 'wb') as out_wf:
        out_wf.setparams(params)
        for frame in frames:
            out_wf.writeframes(frame)

    return {"status": "ok", "audio_url": f"/api/audio?t={random.randint(1, 999999)}"}

@app.get("/api/audio")
async def get_audio(request: Request):
    ip = get_client_ip(request)
    output_path = os.path.join(get_user_dir(ip), "output.wav")
    if os.path.exists(output_path):
        return FileResponse(output_path, media_type="audio/wav")
    return JSONResponse(status_code=404, content={"error": "Файл не найден"})

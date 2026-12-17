import os
import io
import base64
import wave
import random
from fastapi import FastAPI, Request, UploadFile, File, Form
from fastapi.responses import HTMLResponse, Response, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from pymongo import MongoClient

app = FastAPI()
templates = Jinja2Templates(directory="templates")

# Подключение к MongoDB Atlas через переменную окружения MONGO_URI
MONGO_URI = os.environ.get("MONGO_URI")
if not MONGO_URI:
    raise RuntimeError("Не задана переменная окружения MONGO_URI!")

client = MongoClient(MONGO_URI)
db = client["voice_cloner_db"]
users_col = db["users"]

def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host or "127.0.0.1"

def get_or_create_user(ip: str) -> dict:
    user = users_col.find_one({"_id": ip})
    if not user:
        user = {
            "_id": ip,
            "username": f"User_{ip}",
            "active_voice": "voice_1",
            "voices": {
                "voice_1": {"name": "Голос 1", "letters": [], "audio": {}},
                "voice_2": {"name": "Голос 2", "letters": [], "audio": {}}
            }
        }
        users_col.insert_one(user)
    return user

def sanitize_meta(user: dict) -> dict:
    clean_voices = {}
    for v_id, v_data in user.get("voices", {}).items():
        clean_voices[v_id] = {
            "name": v_data.get("name", "Без названия"),
            "letters": v_data.get("letters", [])
        }
    return {
        "username": user.get("username"),
        "active_voice": user.get("active_voice", "voice_1"),
        "voices": clean_voices
    }

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    ip = get_client_ip(request)
    user = get_or_create_user(ip)
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"ip": ip, "meta": sanitize_meta(user)}
    )

@app.get("/api/state")
async def get_state(request: Request):
    ip = get_client_ip(request)
    user = get_or_create_user(ip)
    return sanitize_meta(user)

@app.post("/api/upload_letter")
async def upload_letter(
    request: Request,
    letter: str = Form(...),
    voice_id: str = Form(...),
    audio: UploadFile = File(...)
):
    ip = get_client_ip(request)
    user = get_or_create_user(ip)
    letter_upper = letter.upper()
    
    content = await audio.read()
    audio_b64 = base64.b64encode(content).decode("utf-8")
    
    letters_list = user["voices"][voice_id].get("letters", [])
    if letter_upper not in letters_list:
        letters_list.append(letter_upper)
        
    users_col.update_one(
        {"_id": ip},
        {
            "$set": {
                f"voices.{voice_id}.letters": letters_list,
                f"voices.{voice_id}.audio.{letter_upper}": audio_b64
            }
        }
    )
    
    updated_user = get_or_create_user(ip)
    return {"status": "ok", "meta": sanitize_meta(updated_user)}

class RenameRequest(BaseModel):
    voice_id: str
    new_name: str

@app.post("/api/rename_voice")
async def rename_voice(request: Request, data: RenameRequest):
    ip = get_client_ip(request)
    user = get_or_create_user(ip)
    if data.voice_id in user["voices"]:
        new_title = data.new_name.strip() or "Без названия"
        users_col.update_one(
            {"_id": ip},
            {"$set": {f"voices.{data.voice_id}.name": new_title}}
        )
    updated_user = get_or_create_user(ip)
    return {"status": "ok", "meta": sanitize_meta(updated_user)}

class SynthesizeRequest(BaseModel):
    text: str
    voice_id: str

@app.post("/api/synthesize")
async def synthesize(request: Request, data: SynthesizeRequest):
    ip = get_client_ip(request)
    user = get_or_create_user(ip)
    voice_audio_map = user.get("voices", {}).get(data.voice_id, {}).get("audio", {})
    
    text = data.text.upper()
    frames = []
    params = None
    
    for char in text:
        if char == " ":
            if params:
                silence_frames = int(params.framerate * 0.15) * params.sampwidth * params.nchannels
                frames.append(b'\x00' * silence_frames)
            continue
            
        audio_b64 = voice_audio_map.get(char)
        if audio_b64:
            try:
                wav_bytes = base64.b64decode(audio_b64)
                with wave.open(io.BytesIO(wav_bytes), 'rb') as wf:
                    if not params:
                        params = wf.getparams()
                    frames.append(wf.readframes(wf.getnframes()))
            except Exception:
                continue

    if not frames or not params:
        return JSONResponse(status_code=400, content={
            "error": "Нет записанных букв для этого текста. Запишите хотя бы гласные и согласные из фразы."
        })

    out_buffer = io.BytesIO()
    with wave.open(out_buffer, 'wb') as out_wf:
        out_wf.setparams(params)
        for frame in frames:
            out_wf.writeframes(frame)

    result_b64 = base64.b64encode(out_buffer.getvalue()).decode("utf-8")
    users_col.update_one({"_id": ip}, {"$set": {"last_output": result_b64}})

    return {"status": "ok", "audio_url": f"/api/audio?t={random.randint(1, 999999)}"}

@app.get("/api/audio")
async def get_audio(request: Request):
    ip = get_client_ip(request)
    user = users_col.find_one({"_id": ip})
    if user and user.get("last_output"):
        wav_bytes = base64.b64decode(user["last_output"])
        return Response(content=wav_bytes, media_type="audio/wav")
    return JSONResponse(status_code=404, content={"error": "Аудио не найдено"})

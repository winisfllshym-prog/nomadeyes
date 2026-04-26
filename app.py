from __future__ import annotations

import json
import os
from pathlib import Path

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.requests import Request


BASE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = BASE_DIR / "assets"
VIDEOS_DIR = ASSETS_DIR / "videos"
ENV_PATH = BASE_DIR / ".env"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

VIDEO_ALIASES = {
    "burabay": ("бура", "бураба", "бурабай", "торабай"),
    "charyn": ("шарын", "шатқалы", "шары", "шара", "қарын", "шар"),
    "balkhash": ("балқаш", "алқаш", "қаш"),
}

VIDEO_FILES = {
    "burabay": "Burabay.mp4",
    "charyn": "Charyn Canyon.mp4",
    "balkhash": "balkhash.mp4",
}

GUIDE_PREFIXES = {
    "kk": ("гид",),
    "ru": ("гид",),
    "en": ("guide",),
}

LANGUAGES = {
    "kk": {
        "label": "Қазақ",
        "speech_code": "kk-KZ",
        "commands": ["бурабай", "шарын / шатқалы", "балқаш", "гид <орын>"],
        "ready": "Дайын.",
        "video_answer": {
            "burabay": "Бурабай видеосын ашып жатырмын.",
            "charyn": "Шарын видеосын ашып жатырмын.",
            "balkhash": "Балқаш видеосын ашып жатырмын.",
        },
        "ai_missing": "AI бапталмаған. .env файлына OPENROUTER_API_KEY қосыңыз.",
        "ai_error": "AI жауабын алу мүмкін болмады.",
        "no_match": "Бұл сұранысқа сәйкес бейне немесе жауап табылмады.",
        "guide_system": (
            "You are a concise travel guide. Reply in Kazakh. "
            "Recommend the best places to visit in the requested location. "
            "Use 3 or 4 short bullet points and one final sentence."
        ),
        "guide_prompt": "Мына орын бойынша ең көретін жерлерді ұсын: {place}",
        "general_system": "Reply in Kazakh in 2 or 3 short sentences.",
    },
    "ru": {
        "label": "Русский",
        "speech_code": "ru-RU",
        "commands": ["бурабай", "шарын / шатқалы", "балқаш", "гид <место>"],
        "ready": "Готово.",
        "video_answer": {
            "burabay": "Открываю видео о Бурабае.",
            "charyn": "Открываю видео о Чарыне.",
            "balkhash": "Открываю видео о Балхаше.",
        },
        "ai_missing": "AI не настроен. Добавьте OPENROUTER_API_KEY в .env.",
        "ai_error": "Не удалось получить ответ AI.",
        "no_match": "Для этого запроса не найдено подходящее видео или ответ.",
        "guide_system": (
            "You are a concise travel guide. Reply in Russian. "
            "Recommend the best places to visit in the requested location. "
            "Use 3 or 4 short bullet points and one final sentence."
        ),
        "guide_prompt": "Подскажи лучшие места для посещения в {place}",
        "general_system": "Reply in Russian in 2 or 3 short sentences.",
    },
    "en": {
        "label": "English",
        "speech_code": "en-US",
        "commands": [],
        "ready": "Ready.",
        "video_answer": {
            "burabay": "Opening the Burabay video.",
            "charyn": "Opening the Charyn video.",
            "balkhash": "Opening the Balkhash video.",
        },
        "ai_missing": "AI is not configured. Add OPENROUTER_API_KEY to .env.",
        "ai_error": "Could not get an AI response.",
        "no_match": "No matching video or answer was found for that request.",
        "guide_system": (
            "You are a concise travel guide. Reply in English. "
            "Recommend the best places to visit in the requested location. "
            "Use 3 or 4 short bullet points and one final sentence."
        ),
        "guide_prompt": "Recommend the best places to visit in {place}",
        "general_system": "Reply in English in 2 or 3 short sentences.",
    },
}


def load_env(path: Path = ENV_PATH) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


load_env()
OPENROUTER_MODELS = tuple(
    dict.fromkeys((os.getenv("OPENROUTER_MODEL", "openai/gpt-4o-mini"), "openai/gpt-4.1-mini"))
)

app = FastAPI(title="Nomad Eyes")
app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


class CommandRequest(BaseModel):
    text: str
    language: str


def norm(text: str) -> str:
    return " ".join(text.strip().lower().split())


def get_language(language: str) -> dict:
    config = LANGUAGES.get(language)
    if not config:
        raise HTTPException(status_code=400, detail="Unsupported language.")
    return config


def resolve_video_request(command: str) -> tuple[str, str] | None:
    text = norm(command)
    for name, aliases in VIDEO_ALIASES.items():
        if any(alias in text for alias in aliases):
            filename = VIDEO_FILES[name]
            return name, f"/assets/videos/{filename}"
    return None


def guide_place(command: str, language: str) -> str | None:
    text = norm(command)
    for prefix in GUIDE_PREFIXES[language]:
        token = norm(prefix)
        if text.startswith(token):
            place = text[len(token):].strip(" ,.!?-")
            return place or None
    return None


def ask_openrouter(prompt: str, system_prompt: str, language: str) -> str:
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        return LANGUAGES[language]["ai_missing"]

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://local.nomad-eyes.app",
        "X-OpenRouter-Title": "Nomad Eyes",
    }
    last_error = LANGUAGES[language]["ai_error"]

    for model in OPENROUTER_MODELS:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": 220,
        }
        try:
            response = requests.post(OPENROUTER_URL, headers=headers, json=payload, timeout=45)
            response.raise_for_status()
            data = response.json()
            return data["choices"][0]["message"]["content"].strip()
        except requests.RequestException as exc:
            last_error = f'{LANGUAGES[language]["ai_error"]} {exc}'
        except (KeyError, IndexError, TypeError, ValueError):
            last_error = LANGUAGES[language]["ai_error"]

    return last_error


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    client_languages = {
        key: {
            "label": value["label"],
            "speechCode": value["speech_code"],
            "commands": value["commands"],
            "ready": value["ready"],
        }
        for key, value in LANGUAGES.items()
    }
    return templates.TemplateResponse(
        request,
        "index.html",
        {"request": request, "languages_json": json.dumps(client_languages, ensure_ascii=False)},
    )


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/command")
def handle_command(payload: CommandRequest) -> dict[str, str | None]:
    config = get_language(payload.language)
    command = norm(payload.text)

    if not command:
        return {
            "recognizedText": "",
            "matchedTopic": "",
            "answer": config["no_match"],
            "videoUrl": None,
            "mode": "empty",
        }

    guide_target = guide_place(command, payload.language)
    if guide_target:
        answer = ask_openrouter(
            prompt=config["guide_prompt"].format(place=guide_target),
            system_prompt=config["guide_system"],
            language=payload.language,
        )
        return {
            "recognizedText": payload.text.strip(),
            "matchedTopic": f"Guide: {guide_target}",
            "answer": answer,
            "videoUrl": None,
            "mode": "guide",
        }

    matched_video = resolve_video_request(command)
    if matched_video:
        key, video_url = matched_video
        return {
            "recognizedText": payload.text.strip(),
            "matchedTopic": key.title(),
            "answer": config["video_answer"][key],
            "videoUrl": video_url,
            "mode": "video",
        }

    answer = ask_openrouter(
        prompt=payload.text.strip(),
        system_prompt=config["general_system"],
        language=payload.language,
    )
    return {
        "recognizedText": payload.text.strip(),
        "matchedTopic": "AI",
        "answer": answer,
        "videoUrl": None,
        "mode": "ai",
    }

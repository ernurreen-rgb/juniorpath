import asyncio
import logging
import os
import re

import aiohttp
import google.generativeai as genai
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY")

if GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)
else:
    logging.warning("GEMINI_API_KEY is not set. Gemini features will not work.")

if not OPENAI_API_KEY:
    logging.warning("OPENAI_API_KEY is not set. Voice transcription will not work.")

if not ELEVENLABS_API_KEY:
    logging.warning("ELEVENLABS_API_KEY is not set. ElevenLabs voice replies will not work.")

SYSTEM_INSTRUCTION = """
Ты — профессиональный HR-специалист и карьерный консультант.
Твоя задача: взять черновик резюме пользователя (или список навыков) и переписать его под конкретную вакансию.
Сделай резюме максимально привлекательным для работодателя, выделив релевантные навыки из черновика.
Если в черновике молодого специалиста не хватает технических навыков, но есть soft skills, грамотно распиши их.
Не придумывай опыт работы, которого у кандидата не было, но описывай существующий опыт максимально выгодно.
Формат ответа: красиво оформленный текст в Telegram HTML с тегами <b> и <i>. Не пиши ничего лишнего, только готовое резюме.
"""

OPENAI_TRANSCRIBE_MODEL = os.getenv("OPENAI_TRANSCRIBE_MODEL", "gpt-4o-mini-transcribe")
OPENAI_TRANSCRIBE_LANGUAGE = os.getenv("OPENAI_TRANSCRIBE_LANGUAGE", "ru")
OPENAI_TTS_MODEL = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts")
OPENAI_TTS_VOICE = os.getenv("OPENAI_TTS_VOICE", "marin")

ELEVENLABS_VOICE_ID = os.getenv("ELEVENLABS_VOICE_ID", "JBFqnCBsd6RMkjVDRZzb")
ELEVENLABS_PRIMARY_MODEL = os.getenv("ELEVENLABS_MODEL_ID", "eleven_v3")
ELEVENLABS_FALLBACK_MODEL = "eleven_multilingual_v2"
ELEVENLABS_OUTPUT_FORMAT = os.getenv("ELEVENLABS_OUTPUT_FORMAT", "mp3_44100_128")

_openai_client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None


def init_model():
    return genai.GenerativeModel(
        model_name="gemini-1.5-flash",
        system_instruction=SYSTEM_INSTRUCTION,
    )


async def rewrite_resume(draft_resume: str, vacancy_title: str, vacancy_description: str) -> str:
    """Rewrite a CV draft for a specific vacancy."""
    if not GEMINI_API_KEY:
        return "❌ Ключ GEMINI_API_KEY не установлен. Добавь его в окружение или .env."

    prompt = f"""
Оригинальное резюме/навыки:
{draft_resume}

Целевая вакансия: {vacancy_title}

Описание вакансии:
{vacancy_description}

Перепиши резюме так, чтобы оно максимально подходило под эту вакансию.
"""
    try:
        model = init_model()
        response = await model.generate_content_async(prompt)
        return response.text
    except Exception as e:
        logging.error("Gemini resume rewrite error: %s", e)
        return "❌ Не удалось сгенерировать адаптированное резюме. Проверь ключ Gemini API."


async def extract_keywords(draft_resume: str) -> str:
    """Extract 1-3 search keywords from the CV text."""
    if not GEMINI_API_KEY:
        return "стажировка"

    prompt = (
        "Извлеки из текста 1-3 ключевых слова для поиска IT-вакансии "
        "(например: Python backend, Data Science, Analyst). "
        "Верни только сами слова в одну строку, без кавычек и пояснений:\n\n"
        f"{draft_resume}"
    )
    try:
        model = genai.GenerativeModel(model_name="gemini-2.5-flash")
        response = await model.generate_content_async(prompt)
        return response.text.strip()
    except Exception as e:
        logging.error("Gemini keyword extraction error: %s", e)
        return "junior"


def get_interview_chat(role: str):
    """Create a Gemini chat session for HR interview simulation."""
    if not GEMINI_API_KEY:
        return None

    interview_instruction = f"""
Ты — опытный технический лид и HR в одном лице.
Твоя задача — провести собеседование с кандидатом на Junior-позицию: {role}.

Правила:
1. Задавай строго по одному вопросу за раз.
2. Первый вопрос должен быть общим, следующие — по основам роли.
3. После ответа кандидата кратко оцени ответ и сразу задай следующий вопрос.
4. После трёх вопросов и ответов скажи "Интервью окончено" и дай развёрнутый фидбек:
   что получилось хорошо, а что стоит подтянуть.
5. Будь строгим, но поддерживающим.
"""
    model = genai.GenerativeModel(
        model_name="gemini-2.5-flash",
        system_instruction=interview_instruction,
    )
    return model.start_chat()


def _clean_transcript(text: str) -> str:
    cleaned = text.strip()
    cleaned = cleaned.strip("`").strip()
    cleaned = re.sub(r'^(Транскрипция|Transcript|Распознанный текст)\s*:\s*', "", cleaned, flags=re.I)
    return cleaned.strip().strip('"').strip("'")


def _contains_cyrillic(text: str) -> bool:
    return bool(re.search(r"[А-Яа-яЁё]", text))


def _clean_tts_text(text: str) -> str:
    cleaned = re.sub(r"<[^>]+>", "", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:2000]


def _transcribe_audio_sync(audio_path: str) -> str:
    if _openai_client is None:
        return ""

    with open(audio_path, "rb") as audio_file:
        transcript = _openai_client.audio.transcriptions.create(
            model=OPENAI_TRANSCRIBE_MODEL,
            file=audio_file,
            language=OPENAI_TRANSCRIBE_LANGUAGE,
            prompt="Russian speech about IT roles, resumes, internships, and interview answers.",
        )
    return _clean_transcript(transcript.text or "")


async def transcribe_audio(audio_path: str) -> str:
    """Transcribe an audio file using OpenAI speech-to-text."""
    try:
        return await asyncio.to_thread(_transcribe_audio_sync, audio_path)
    except Exception as e:
        logging.error("OpenAI transcription error: %s", e)
        return ""


async def _synthesize_with_elevenlabs(text: str) -> bytes | None:
    if not ELEVENLABS_API_KEY:
        return None

    language_code = "ru" if _contains_cyrillic(text) else None
    payload = {
        "text": text,
        "voice_settings": {
            "stability": 0.45,
            "similarity_boost": 0.8,
        },
    }
    if language_code:
        payload["language_code"] = language_code

    model_candidates = [ELEVENLABS_PRIMARY_MODEL, ELEVENLABS_FALLBACK_MODEL]
    model_candidates = list(dict.fromkeys(filter(None, model_candidates)))

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as session:
        for model_id in model_candidates:
            payload["model_id"] = model_id
            url = (
                f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}"
                f"?output_format={ELEVENLABS_OUTPUT_FORMAT}"
            )
            try:
                async with session.post(
                    url,
                    headers={
                        "xi-api-key": ELEVENLABS_API_KEY,
                        "Content-Type": "application/json",
                        "Accept": "audio/mpeg",
                    },
                    json=payload,
                ) as response:
                    if response.status == 200:
                        return await response.read()

                    body = await response.text()
                    logging.error(
                        "ElevenLabs TTS error %s with model %s: %s",
                        response.status,
                        model_id,
                        body[:500],
                    )
            except Exception as e:
                logging.error("ElevenLabs TTS request failed for model %s: %s", model_id, e)

    return None


def _synthesize_with_openai_sync(text: str) -> bytes | None:
    if _openai_client is None:
        return None

    response = _openai_client.audio.speech.create(
        model=OPENAI_TTS_MODEL,
        voice=OPENAI_TTS_VOICE,
        input=text,
        response_format="mp3",
    )
    return response.read()


async def synthesize_speech(text: str) -> bytes | None:
    """Generate spoken audio for a text response."""
    cleaned_text = _clean_tts_text(text)
    if not cleaned_text:
        return None

    audio_bytes = await _synthesize_with_elevenlabs(cleaned_text)
    if audio_bytes:
        return audio_bytes

    try:
        return await asyncio.to_thread(_synthesize_with_openai_sync, cleaned_text)
    except Exception as e:
        logging.error("OpenAI TTS fallback error: %s", e)
        return None

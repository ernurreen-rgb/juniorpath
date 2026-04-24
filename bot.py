import asyncio
import html
import logging
import os
import random
import re
import tempfile

from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from dotenv import load_dotenv

from ai_service import (
    extract_keywords,
    get_interview_chat,
    rewrite_resume,
    synthesize_speech,
    transcribe_audio,
)
from hh_api import format_vacancy, get_junior_vacancies, get_vacancy_details

logging.basicConfig(level=logging.INFO)

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")

if not BOT_TOKEN:
    logging.error("BOT_TOKEN не найден. Добавь его в .env или окружение.")
    raise SystemExit(1)

SEARCH_BUTTON = "🔍 Найти стажировку/работу"
CV_BUTTON = "📝 Моё резюме"
INTERVIEW_BUTTON = "🎙 Симуляция HR-интервью"
STOP_WORDS = {"хватит", "стоп", "stop", "закончить", "отмена"}

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML"))
dp = Dispatcher()

user_cvs: dict[int, str] = {}
active_interviews: dict[int, object] = {}


class CVState(StatesGroup):
    waiting_for_cv = State()


class InterviewState(StatesGroup):
    waiting_for_role = State()
    in_progress = State()


def get_main_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=SEARCH_BUTTON)],
            [KeyboardButton(text=CV_BUTTON)],
            [KeyboardButton(text=INTERVIEW_BUTTON)],
        ],
        resize_keyboard=True,
    )


def is_stop_command(text: str) -> bool:
    normalized = text.strip().lower()
    return normalized in STOP_WORDS


def render_model_text(text: str) -> str:
    return html.escape((text or "").strip())


async def download_voice_message(voice: types.Voice) -> str:
    file = await bot.get_file(voice.file_id)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".ogg") as temp_file:
        await bot.download(file, destination=temp_file)
        return temp_file.name


async def send_voice_reply(message: types.Message, text: str) -> None:
    try:
        audio_bytes = await synthesize_speech(text)
        if not audio_bytes:
            return

        audio_file = BufferedInputFile(audio_bytes, filename="interview_reply.mp3")
        await message.answer_audio(
            audio=audio_file,
            title="AI voice reply",
            performer="Career AI Advisor",
            caption="🔊 AI-голосовой ответ",
        )
    except Exception as e:
        logging.exception("Voice reply send failed: %s", e)


async def start_interview_session(message: types.Message, state: FSMContext, role: str) -> None:
    chat = get_interview_chat(role)
    if not chat:
        await message.answer(
            "Ошибка: Gemini API не настроен. Проверь GEMINI_API_KEY.",
            reply_markup=get_main_keyboard(),
        )
        await state.clear()
        return

    active_interviews[message.from_user.id] = chat
    await message.answer(
        (
            f"🚀 Начинаем симуляцию собеседования на позицию <b>{html.escape(role)}</b>.\n\n"
            "Можно отвечать текстом или голосовым сообщением. "
            "Бот будет присылать текст и AI-аудио ответ.\n"
            "Чтобы завершить интервью, напиши или скажи <b>стоп</b>."
        )
    )

    try:
        response = await chat.send_message_async(
            "Кандидат готов. Поздоровайся, назови роль и задай первый вопрос."
        )
        await message.answer(render_model_text(response.text))
        await send_voice_reply(message, response.text)
        await state.set_state(InterviewState.in_progress)
    except Exception as e:
        logging.exception("Interview startup error: %s", e)
        await message.answer(
            "Не удалось запустить интервью. Попробуй ещё раз позже.",
            reply_markup=get_main_keyboard(),
        )
        await state.clear()


async def finish_interview(message: types.Message, state: FSMContext, text: str) -> None:
    await message.answer(text, reply_markup=get_main_keyboard())
    active_interviews.pop(message.from_user.id, None)
    await state.clear()


async def process_interview_turn(message: types.Message, state: FSMContext, user_reply: str) -> None:
    if is_stop_command(user_reply):
        await finish_interview(message, state, "Симуляция завершена. Можешь вернуться к меню.")
        return

    chat = active_interviews.get(message.from_user.id)
    if not chat:
        await finish_interview(
            message,
            state,
            "Сессия устарела. Запусти интервью заново через меню.",
        )
        return

    wait_msg = await message.answer("Анализирую ответ и готовлю следующий вопрос...")
    try:
        response = await chat.send_message_async(user_reply)
        await wait_msg.edit_text(render_model_text(response.text))
        await send_voice_reply(message, response.text)

        lowered = response.text.lower()
        if (
            "интервью окончено" in lowered
            or "собеседование окончено" in lowered
            or ("фидбек" in lowered and len(chat.history) > 6)
        ):
            await finish_interview(
                message,
                state,
                "Тренировка завершена. Можешь вернуться к поиску вакансий.",
            )
    except Exception as e:
        logging.exception("Interview progression error: %s", e)
        await wait_msg.edit_text(
            "Произошла ошибка при обращении к ИИ. Попробуй ещё раз или скажи 'стоп'."
        )


@dp.message(Command("start"))
async def cmd_start(message: types.Message) -> None:
    welcome_text = (
        "👋 Привет! Я твой карьерный AI-ассистент.\n\n"
        "Я помогу найти первую стажировку или junior-вакансию в Казахстане, "
        "адаптировать резюме под вакансию и потренировать HR-интервью.\n\n"
        "Сначала открой <b>«📝 Моё резюме»</b>, затем попробуй поиск или интервью."
    )
    await message.answer(welcome_text, reply_markup=get_main_keyboard())


@dp.message(F.text == SEARCH_BUTTON)
async def search_internships(message: types.Message, state: FSMContext) -> None:
    user_cv = user_cvs.get(message.from_user.id)
    query = "стажировка"

    if user_cv:
        await message.answer("🧠 Анализирую твоё резюме для точного поиска...")
        query = await extract_keywords(user_cv)
        logging.info("AI extracted query: %s", query)
        await message.answer(f"🎯 Ищу вакансии по запросу: <b>{html.escape(query)}</b>")
    else:
        await message.answer("⏳ Ищу свежие стажировки и junior-вакансии в Казахстане...")

    page = 0 if query != "стажировка" else random.randint(0, 2)
    vacancies = await get_junior_vacancies(query, page)
    logging.info("Found %s vacancies for query '%s'", len(vacancies), query)

    if not vacancies:
        if user_cv:
            await message.answer(
                (
                    f"По узкому запросу <b>{html.escape(query)}</b> вакансий без опыта сейчас не нашлось.\n"
                    "Показываю более общий поиск по junior-ролям..."
                )
            )
        vacancies = await get_junior_vacancies("junior", page=0)
        if not vacancies:
            vacancies = await get_junior_vacancies("", page=0)

    if not vacancies:
        await message.answer("Пока не удалось найти подходящие вакансии. Попробуй позже.")
        return

    await message.answer("<b>💼 Вот несколько свежих вариантов:</b>")

    for vacancy in vacancies:
        vacancy_text = format_vacancy(vacancy)
        vacancy_id = vacancy.get("id")
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="✨ Адаптировать моё резюме",
                        callback_data=f"adapt_{vacancy_id}",
                    )
                ]
            ]
        )
        await message.answer(vacancy_text, reply_markup=markup)


@dp.message(F.text == CV_BUTTON)
async def start_cv_input(message: types.Message, state: FSMContext) -> None:
    user_cv = user_cvs.get(message.from_user.id)

    if user_cv:
        await message.answer(
            (
                f"📄 <b>Твоё текущее резюме:</b>\n\n{user_cv}\n\n"
                "Если хочешь обновить его, просто отправь новый текст."
            )
        )
    else:
        await message.answer(
            (
                "Отправь текстом своё текущее резюме, список навыков, образование "
                "или просто кратко расскажи о себе.\n\n"
                "<i>Чем подробнее, тем лучше я смогу адаптировать его под вакансии.</i>"
            )
        )

    await state.set_state(CVState.waiting_for_cv)


@dp.message(CVState.waiting_for_cv, F.text)
async def process_cv(message: types.Message, state: FSMContext) -> None:
    user_cvs[message.from_user.id] = message.text
    await message.answer(
        (
            "✅ Отлично, резюме сохранено.\n\n"
            "Теперь можно искать вакансии и адаптировать резюме под конкретные позиции."
        ),
        reply_markup=get_main_keyboard(),
    )
    await state.clear()


@dp.callback_query(F.data.startswith("adapt_"))
async def process_adapt(callback: CallbackQuery, state: FSMContext) -> None:
    vacancy_id = callback.data.split("_", maxsplit=1)[1]
    user_cv = user_cvs.get(callback.from_user.id)

    if not user_cv:
        await callback.answer("Сначала добавь своё резюме.", show_alert=True)
        await callback.message.answer(
            "Нажми <b>«📝 Моё резюме»</b> и отправь текст резюме."
        )
        return

    await callback.answer("Запускаю адаптацию резюме...")
    progress_message = await callback.message.answer(
        "Загружаю детали вакансии и анализирую требования..."
    )

    vacancy_details = await get_vacancy_details(vacancy_id)
    if not vacancy_details:
        await progress_message.edit_text("Не удалось загрузить данные вакансии.")
        return

    vacancy_title = vacancy_details.get("name", "Без названия")
    vacancy_description = vacancy_details.get("description", "Описание отсутствует")
    vacancy_description_clean = re.sub(r"<[^<]+>", "", vacancy_description)

    await progress_message.edit_text("Генерирую адаптированное резюме...")
    rewritten = await rewrite_resume(user_cv, vacancy_title, vacancy_description_clean)

    await progress_message.edit_text(
        (
            f"🎯 <b>Готово! Резюме под вакансию «{html.escape(vacancy_title)}»</b>\n\n"
            f"{rewritten}"
        )
    )


@dp.message(F.text == INTERVIEW_BUTTON)
async def start_interview_request(message: types.Message, state: FSMContext) -> None:
    await message.answer(
        (
            "К какой IT-роли готовимся?\n"
            "Например: Python Developer, QA Engineer, Data Analyst.\n\n"
            "Можешь написать текстом или отправить голосовое сообщение."
        ),
        reply_markup=types.ReplyKeyboardRemove(),
    )
    await state.set_state(InterviewState.waiting_for_role)


@dp.message(InterviewState.waiting_for_role, F.text)
async def init_interview_from_text(message: types.Message, state: FSMContext) -> None:
    await start_interview_session(message, state, message.text.strip())


@dp.message(InterviewState.waiting_for_role, F.voice)
async def init_interview_from_voice(message: types.Message, state: FSMContext) -> None:
    wait_msg = await message.answer("Распознаю голосовое сообщение...")
    audio_path = await download_voice_message(message.voice)
    try:
        role = await transcribe_audio(audio_path)
    finally:
        try:
            os.remove(audio_path)
        except OSError:
            pass

    if not role:
        await wait_msg.edit_text(
            "Не удалось распознать роль из голосового сообщения. Попробуй ещё раз или напиши текстом."
        )
        return

    await wait_msg.edit_text(f"🎤 Распознал роль: <b>{html.escape(role)}</b>")
    await start_interview_session(message, state, role)


@dp.message(InterviewState.in_progress, F.text)
async def interview_process_text(message: types.Message, state: FSMContext) -> None:
    await process_interview_turn(message, state, message.text)


@dp.message(InterviewState.in_progress, F.voice)
async def interview_process_voice(message: types.Message, state: FSMContext) -> None:
    wait_msg = await message.answer("Распознаю голосовой ответ...")
    audio_path = await download_voice_message(message.voice)
    try:
        transcript = await transcribe_audio(audio_path)
    finally:
        try:
            os.remove(audio_path)
        except OSError:
            pass

    if not transcript:
        await wait_msg.edit_text(
            "Не удалось распознать голос. Попробуй ещё раз, говори чуть медленнее или ответь текстом."
        )
        return

    await wait_msg.edit_text(f"🎤 Распознал: <i>{html.escape(transcript)}</i>")
    await process_interview_turn(message, state, transcript)


async def main() -> None:
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())

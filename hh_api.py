import json
import logging
import re

import aiohttp

API_URL = "https://api.hh.ru/vacancies"
WEB_SEARCH_URL = "https://hh.kz/search/vacancy"
WEB_VACANCY_URL = "https://hh.kz/vacancy"
WEB_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/135.0.0.0 Safari/537.36"
    )
}
INITIAL_STATE_RE = re.compile(
    r'<template[^>]*id="HH-Lux-InitialState"[^>]*>(.*?)</template>',
    re.S,
)
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)


async def _fetch_initial_state(url: str, params: dict | None = None) -> dict:
    """Read SSR state from public hh.kz pages."""
    try:
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
            async with session.get(url, params=params, headers=WEB_HEADERS) as response:
                if response.status != 200:
                    logging.error("HH web page error %s for %s", response.status, url)
                    return {}

                html = await response.text()
    except Exception as e:
        logging.error("Error fetching HH web page %s: %s", url, e)
        return {}

    match = INITIAL_STATE_RE.search(html)
    if not match:
        logging.error("HH initial state not found on %s", url)
        return {}

    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError as e:
        logging.error("HH initial state parse error on %s: %s", url, e)
        return {}


def _format_compensation(compensation: dict | None) -> str:
    if not compensation or compensation.get("noCompensation") is not None:
        return "Зарплата не указана"

    salary_from = compensation.get("from") or compensation.get("perModeFrom")
    salary_to = compensation.get("to") or compensation.get("perModeTo")
    currency = compensation.get("currencyCode", "KZT")

    if salary_from and salary_to:
        return f"от {salary_from} до {salary_to} {currency}"
    if salary_from:
        return f"от {salary_from} {currency}"
    if salary_to:
        return f"до {salary_to} {currency}"

    return "Зарплата не указана"


def _map_web_vacancy(vacancy: dict) -> dict:
    vacancy_id = str(vacancy.get("vacancyId", ""))
    return {
        "id": vacancy_id,
        "name": vacancy.get("name", "Без названия"),
        "employer": {
            "name": vacancy.get("company", {}).get("name", "Не указан"),
        },
        "alternate_url": vacancy.get("links", {}).get(
            "desktop",
            f"{WEB_VACANCY_URL}/{vacancy_id}",
        ),
        "salary_text": _format_compensation(vacancy.get("compensation")),
    }


async def _get_vacancies_via_web(query: str, page: int) -> list[dict]:
    params = {
        "text": query,
        "area": 40,
        "experience": "noExperience",
        "page": page,
    }

    state = await _fetch_initial_state(WEB_SEARCH_URL, params=params)
    vacancies = state.get("vacancySearchResult", {}).get("vacancies", [])
    return [_map_web_vacancy(vacancy) for vacancy in vacancies[:5]]


async def _get_vacancies_via_api(query: str, page: int) -> list[dict]:
    params = {
        "text": query,
        "area": 40,
        "experience": "noExperience",
        "per_page": 5,
        "page": page,
        "host": "hh.kz",
    }

    try:
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
            async with session.get(API_URL, params=params, headers=WEB_HEADERS) as response:
                if response.status == 200:
                    data = await response.json()
                    return data.get("items", [])

                body = await response.text()
                logging.error("HH API error %s: %s", response.status, body[:300])
                return []
    except Exception as e:
        logging.error("Error fetching vacancies via API: %s", e)
        return []


async def _get_vacancy_details_via_api(vacancy_id: str) -> dict:
    url = f"{API_URL}/{vacancy_id}"

    try:
        async with aiohttp.ClientSession(timeout=REQUEST_TIMEOUT) as session:
            async with session.get(url, headers=WEB_HEADERS) as response:
                if response.status == 200:
                    return await response.json()

                body = await response.text()
                logging.error("HH API detail error %s: %s", response.status, body[:300])
                return {}
    except Exception as e:
        logging.error("Error fetching vacancy details via API: %s", e)
        return {}


async def get_junior_vacancies(query: str = "стажировка", page: int = 0):
    """
    Get vacancies for interns and junior candidates in Kazakhstan.
    Prefer the public hh.kz page because vacancy API endpoints may return 403.
    """
    vacancies = await _get_vacancies_via_web(query, page)
    if vacancies:
        return vacancies

    logging.warning("HH web search returned no vacancies for query '%s', trying API", query)
    return await _get_vacancies_via_api(query, page)


async def get_vacancy_details(vacancy_id: str) -> dict:
    """Get detailed vacancy data by ID."""
    state = await _fetch_initial_state(f"{WEB_VACANCY_URL}/{vacancy_id}")
    vacancy = state.get("vacancyView")
    if vacancy:
        return {
            "id": str(vacancy.get("vacancyId", vacancy_id)),
            "name": vacancy.get("name", "Без названия"),
            "description": vacancy.get("description", ""),
            "alternate_url": f"{WEB_VACANCY_URL}/{vacancy_id}",
        }

    logging.warning("HH web vacancy page failed for %s, trying API", vacancy_id)
    return await _get_vacancy_details_via_api(vacancy_id)


def format_vacancy(vacancy: dict) -> str:
    """Format vacancy data for Telegram output."""
    name = vacancy.get("name", "Без названия")
    employer = vacancy.get("employer", {}).get("name", "Не указан")
    alternate_url = vacancy.get("alternate_url", "")

    salary_info = vacancy.get("salary_text", "Зарплата не указана")
    salary = vacancy.get("salary")
    if salary:
        salary_from = salary.get("from")
        salary_to = salary.get("to")
        currency = salary.get("currency", "KZT")

        if salary_from and salary_to:
            salary_info = f"от {salary_from} до {salary_to} {currency}"
        elif salary_from:
            salary_info = f"от {salary_from} {currency}"
        elif salary_to:
            salary_info = f"до {salary_to} {currency}"

    text = f"🔹 <b>{name}</b>\n"
    text += f"🏢 Компания: {employer}\n"
    text += f"💰 Зарплата: {salary_info}\n"
    text += f"🔗 Ссылка: {alternate_url}\n"
    return text

import os
import sqlite3
import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict

import requests
from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from dotenv import load_dotenv

# === Настройка ===
load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
NEWS_API_KEY = os.getenv("NEWS_API_KEY", "")

if not BOT_TOKEN:
    raise ValueError("Укажите BOT_TOKEN в .env")

bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)
router = Router()
DB_PATH = "user_data.db"


# === База данных ===
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS user_settings (
            user_id INTEGER PRIMARY KEY,
            language TEXT DEFAULT 'ru',
            topics TEXT DEFAULT 'искусственный интеллект, космос, здоровье'
        )
    """)
    conn.commit()
    conn.close()


def get_user_settings(user_id: int) -> dict:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT language, topics FROM user_settings WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    if row:
        return {"language": row[0], "topics": row[1]}
    return {"language": "ru", "topics": "искусственный интеллект, космос, здоровье"}


def save_user_settings(user_id: int, topics: str):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
        INSERT OR REPLACE INTO user_settings (user_id, language, topics)
        VALUES (?, 'ru', ?)
    """, (user_id, topics))
    conn.commit()
    conn.close()


# === Кэш только для новостей и поиска вики (не для random) ===
_news_cache: Dict[str, tuple] = {}  # "тема_ru" → (articles, timestamp)
_wiki_search_cache: Dict[str, tuple] = {}  # "запрос_ru" → (result, timestamp)


def get_cached_news(key: str, ttl_minutes: int = 60) -> Optional[list]:
    if key in _news_cache:
        data, timestamp = _news_cache[key]
        if datetime.now() - timestamp < timedelta(minutes=ttl_minutes):
            return data
    return None


def set_cached_news(key: str, articles: list):
    _news_cache[key] = (articles, datetime.now())


def get_cached_wiki(key: str, ttl_minutes: int = 120) -> Optional[dict]:
    if key in _wiki_search_cache:
        data, timestamp = _wiki_search_cache[key]
        if datetime.now() - timestamp < timedelta(minutes=ttl_minutes):
            return data
    return None


def set_cached_wiki(key: str, data: dict):
    _wiki_search_cache[key] = (data, datetime.now())


# === Заголовки для Wikimedia (обязательно!) ===
WIKI_HEADERS = {
    "User-Agent": "NewsBot/1.0 (https://t.me/your_news_bot; dev@example.org) python-requests"
}


# === API: Новости ===
def fetch_news(query: str, lang: str = "ru", page_size: int = 5) -> List[dict]:
    if not NEWS_API_KEY:
        return []
    url = "https://newsapi.org/v2/everything"
    params = {
        "q": query,
        "language": lang,
        "sortBy": "publishedAt",
        "pageSize": page_size,
        "apiKey": NEWS_API_KEY
    }
    try:
        res = requests.get(url, params=params, timeout=8)
        res.raise_for_status()
        data = res.json()
        return data.get("articles", []) if data.get("status") == "ok" else []
    except Exception as e:
        logger.error(f"NewsAPI error for '{query}': {e}")
        return []


def get_fallback_news(topic: str = "технологии") -> List[dict]:
    now = datetime.now()
    examples = {
        "искусственный интеллект": [
            {"title": "Российские учёные создали ИИ, предсказывающий рак на ранних стадиях",
             "desc": "Алгоритм достиг 94% точности на выборке из 10 000 снимков",
             "url": "https://example.ru/ai-cancer"},
            {"title": "Яндекс представил новую версию Яндекс.Алисы с поддержкой голосовых команд в офлайне",
             "desc": "Модель работает даже без интернета на устройствах с 2+ ГБ ОЗУ",
             "url": "https://example.ru/alisa-offline"}
        ],
        "космос": [
            {"title": "Роскосмос запустил спутник «Арктика-М2» для мониторинга Арктики",
             "desc": "Аппарат будет следить за ледовой обстановкой и климатом",
             "url": "https://example.ru/arctica-m2"},
        ],
        "здоровье": [
            {"title": "Новый метод МРТ позволяет выявлять болезнь Альцгеймера за 5 лет до симптомов",
             "desc": "Разработка учёных из Сколтеха одобрена Минздравом",
             "url": "https://example.ru/mri-alz"},
        ],
        "технологии": [
            {"title": "⚡ В России запущен первый в мире квантовый интернет-сегмент между Москвой и Сколково",
             "desc": "Скорость передачи — 10 Гбит/с с абсолютной защитой от прослушивания",
             "url": "https://example.ru/quantum-net"},
            {"title": "🔋 НИТУ МИСиС представил батарею, заряжающуюся за 30 секунд",
             "desc": "Технология основана на графеновых нанотрубках",
             "url": "https://example.ru/fast-battery"},
            {"title": "🧠 Нейроинтерфейс «Нейронет» позволил парализованному пациенту управлять роботом силой мысли",
             "desc": "Испытания прошли в Центре Бурденко",
             "url": "https://example.ru/neuro-robot"}
        ]
    }
    base = examples.get(topic.lower(), examples["технологии"])
    return [
        {
            "title": item["title"],
            "description": item["desc"],
            "url": item["url"],
            "publishedAt": (now - timedelta(hours=i)).isoformat()
        }
        for i, item in enumerate(base)
    ]


# === API: Википедия ===
def search_wikipedia(query: str) -> Optional[dict]:
    """Поиск по запросу в русской Википедии"""
    api_url = "https://ru.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "list": "search",
        "srsearch": query,
        "srprop": "",
        "srlimit": 1,
        "utf8": 1,
    }

    try:
        res = requests.get(api_url, params=params, headers=WIKI_HEADERS, timeout=6)
        res.raise_for_status()
        data = res.json()
        search_results = data.get("query", {}).get("search", [])
        if not search_results:
            return None

        page_title = search_results[0]["title"]
        # Получаем extract
        extract_params = {
            "action": "query",
            "format": "json",
            "prop": "extracts",
            "exintro": 1,
            "explaintext": 1,
            "redirects": 1,
            "titles": page_title,
        }
        res2 = requests.get(api_url, params=extract_params, headers=WIKI_HEADERS, timeout=6)
        res2.raise_for_status()
        data2 = res2.json()

        pages = data2.get("query", {}).get("pages", {})
        page_id = next(iter(pages))
        page_data = pages[page_id]

        summary = page_data.get("extract", "Краткое описание недоступно.").strip()
        if len(summary) > 300:
            summary = summary[:297].rsplit(" ", 1)[0] + "…"

        url = f"https://ru.wikipedia.org/wiki/{page_title.replace(' ', '_')}"
        return {
            "title": page_title,
            "summary": summary,
            "url": url
        }

    except Exception as e:
        logger.error(f"Wikipedia search error for '{query}': {e}")
        return None


def get_random_wikipedia_article() -> Optional[dict]:
    """Получает случайную статью из русской Википедии"""
    api_url = "https://ru.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "format": "json",
        "generator": "random",
        "grnnamespace": 0,
        "grnlimit": 1,
        "prop": "extracts|info",
        "exintro": 1,
        "explaintext": 1,
        "inprop": "url",
    }

    try:
        res = requests.get(api_url, params=params, headers=WIKI_HEADERS, timeout=8)
        res.raise_for_status()
        data = res.json()

        pages = data.get("query", {}).get("pages", {})
        if not pages:
            return None

        page = next(iter(pages.values()))
        title = page.get("title")
        url = page.get("fullurl") or f"https://ru.wikipedia.org/wiki/{title.replace(' ', '_')}"
        summary = page.get("extract", "Краткое описание недоступно.").strip()

        if len(summary) > 300:
            summary = summary[:297].rsplit(" ", 1)[0] + "…"

        return {
            "title": title,
            "summary": summary,
            "url": url
        }

    except Exception as e:
        logger.error(f"Wikipedia random article error: {e}")
        return None


# === FSM: настройки ===
class SettingsStates(StatesGroup):
    entering_topics = State()


# === Команды ===
@router.message(Command("start"))
async def cmd_start(message: Message):
    await message.answer(
        "👋 Привет! Я — Новостной Ассистент.\n\n"
        "📌 Возможности:\n"
        "/news — интересные новости по вашим темам\n"
        "/news космос — по конкретной теме\n"
        "/wiki — случайная статья из Википедии 🎲\n"
        "/wiki байкал — поиск по запросу\n"
        "/settings — выбрать темы\n\n"
        "По умолчанию: *искусственный интеллект, космос, здоровье*",
        parse_mode="Markdown"
    )


@router.message(Command("settings"))
async def cmd_settings(message: Message, state: FSMContext):
    settings = get_user_settings(message.from_user.id)
    await message.answer(
        f"Текущие темы: `{settings['topics']}`\n\n"
        "✏️ Введите новые темы через запятую:\n"
        "Пример: `ИИ, квантовые компьютеры, биотехнологии, экология`\n\n"
        "⚠️ Чем точнее формулировка — тем релевантнее новости.",
        parse_mode="Markdown"
    )
    await state.set_state(SettingsStates.entering_topics)


@router.message(SettingsStates.entering_topics)
async def save_topics(message: Message, state: FSMContext):
    topics = message.text.strip()
    if len(topics) > 200:
        await message.answer("Слишком длинный ввод. Попробуйте короче.")
        return
    if not topics:
        topics = "искусственный интеллект, космос, здоровье"
    save_user_settings(message.from_user.id, topics)
    await message.answer(f"✅ Темы обновлены:\n`{topics}`", parse_mode="Markdown")
    await state.clear()


@router.message(Command("news"))
async def cmd_news(message: Message, command: CommandObject = None):
    user_id = message.from_user.id
    settings = get_user_settings(user_id)

    if command and command.args:
        topic = command.args.strip()
        cache_key = f"{topic}_ru"
        articles = get_cached_news(cache_key)
        if articles is None:
            articles = fetch_news(topic, lang="ru", page_size=4)
            if not articles:
                articles = get_fallback_news(topic)
            set_cached_news(cache_key, articles)

        text = f"📰 *Новости по теме: «{topic}»*\n\n"
        for i, a in enumerate(articles[:4], 1):
            title = a["title"].strip()
            desc = (a.get("description") or "—")[:100] + "…"
            url = a["url"]
            text += f"{i}. *{title}*\n{desc}\n[Читать →]({url})\n\n"
        await message.answer(text, parse_mode="Markdown", disable_web_page_preview=True)
        return

    topics = [t.strip() for t in settings["topics"].split(",") if t.strip()]
    if not topics:
        topics = ["технологии"]

    articles = []
    seen_titles = set()
    for topic in topics[:3]:
        cache_key = f"{topic}_ru"
        cached = get_cached_news(cache_key)
        if cached is None:
            cached = fetch_news(topic, lang="ru", page_size=1)
            if not cached:
                cached = get_fallback_news(topic)[:1]
            set_cached_news(cache_key, cached)
        for a in cached:
            title = a["title"].strip()
            if title not in seen_titles:
                seen_titles.add(title)
                a["_topic"] = topic
                articles.append(a)
                break

    if len(articles) < 3:
        extra = fetch_news("технологии OR наука", lang="ru", page_size=3 - len(articles))
        if not extra:
            extra = get_fallback_news("технологии")[:(3 - len(articles))]
        for a in extra:
            title = a["title"].strip()
            if title not in seen_titles:
                seen_titles.add(title)
                a["_topic"] = "технологии"
                articles.append(a)

    articles = articles[:3]
    text = "🔥 *Интересные новости для вас*\n\n"
    for a in articles:
        topic = a.get("_topic", "тема")
        title = a["title"].strip()
        desc = (a.get("description") or "—")[:90] + "…"
        url = a["url"]
        text += f"▫️ *{topic}*: {title}\n{desc}\n[Читать →]({url})\n\n"
    text += "💡 Попробуйте: `/news биотехнологии`, `/news экология`, `/wiki`"
    await message.answer(text, parse_mode="Markdown", disable_web_page_preview=True)


# === /wiki — случайная статья или поиск ===
@router.message(Command("wiki"))
async def cmd_wiki(message: Message, command: CommandObject = None):
    if not command or not command.args:
        # Случайная статья
        await message.answer("🎲 Ищу случайную статью в Википедии...")
        result = get_random_wikipedia_article()
        if not result:
            await message.answer("❌ Не удалось получить случайную статью. Попробуйте позже.")
            return

        text = (
            f"🎲 *Случайная статья: {result['title']}*\n\n"
            f"{result['summary']}\n\n"
            f"[📖 Читать на Википедии →]({result['url']})"
        )
        await message.answer(text, parse_mode="Markdown", disable_web_page_preview=True)
        return

    # Поиск по запросу
    query = command.args.strip()
    if len(query) < 2:
        await message.answer("🔤 Запрос должен быть не короче 2 символов.")
        return

    cache_key = f"{query}_ru"
    result = get_cached_wiki(cache_key)
    if result is None:
        result = search_wikipedia(query)
        if result:
            set_cached_wiki(cache_key, result)

    if not result:
        await message.answer(
            f"❌ Не удалось найти статью по запросу *«{query}»* в русской Википедии.",
            parse_mode="Markdown"
        )
        return

    text = (
        f"📘 *{result['title']}*\n\n"
        f"{result['summary']}\n\n"
        f"[📖 Читать на Википедии →]({result['url']})"
    )
    await message.answer(text, parse_mode="Markdown", disable_web_page_preview=True)


# === Запуск ===
async def main():
    init_db()
    dp.include_router(router)
    logger.info("✅ Бот запущен (User-Agent для Википедии настроен)")
    await dp.start_polling(bot)


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
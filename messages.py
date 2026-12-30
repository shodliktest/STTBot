"""Bot interfeysi matnlari: o'zbek, rus, ingliz. `t(lang, kalit, ...)` orqali olinadi."""

LANGS = ("uz", "ru", "en")
DEFAULT_LANG = "uz"
MAX_MB = 20  # bot_handlers haqiqiy chegarani o'rnatadi
LANG_BUTTONS = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}
TARGETS = ("uz", "ru", "en", "ar")  # tarjima tillari
FLAGS = {"uz": "🇺🇿", "ru": "🇷🇺", "en": "🇬🇧", "ar": "🇸🇦"}

_STRINGS: dict[str, dict[str, str]] = {
    "uz": {
        "welcome": ("👋 <b>Assalomu alaykum, {name}!</b>\n\n🎙 <b>SHodlik AI</b> botiga xush kelibsiz.\n"
                    "Men audioni matnga aylantirib, tarjima qilib beraman.\n\n"
                    "🚀 <b>Boshlash uchun ovozli xabar, audio yoki video yuboring!</b>"),
        "guide": ("👋 <b>Salom, {name}!</b>\n\nMen matnli xabarni tushunmayman, faqat audio va video bilan ishlayman.\n\n"
                  "1️⃣ Ovozli xabar, audio yoki video yuboring.\n2️⃣ Tarjima, ko'rinish va formatni tanlang.\n"
                  "3️⃣ Natija audioingizga javob sifatida keladi."),
        "help": ("📚 <b>Botdan qanday foydalaniladi?</b>\n\n1. Audio, ovozli xabar yoki video yuboring.\n"
                 "2. Bot tilni aniqlab, matnga aylantiradi.\n3. Tarjima tilini tanlang (yoki faqat original).\n"
                 "4. Ko'rinish: vaqtlar bilan yoki yaxlit matn.\n5. Format: PDF, chat yoki HTML (audio + karaoke).\n\n"
                 "⚠️ <i>Fayl hajmi {mb} MB dan oshmasligi kerak.</i>"),
        "menu_start": "🎧 Tahlil boshlash", "menu_site": "🌐 Saytga kirish", "menu_contact": "👨‍💻 Bog'lanish",
        "menu_help": "ℹ️ Yordam", "menu_lang": "⚙️ Til",
        "send_audio": "🎙 Ovozli xabar, audio yoki video yuboring.",
        "web_prompt": "Veb-sahifaga o'tish:", "web_btn": "🌐 Saytni ochish",
        "contact_prompt": "👨‍💻 Admin bilan bog'lanish uchun tugmani bosing:", "contact_btn": "✍️ Adminga xabar yozish",
        "write_msg": "📝 <b>Xabaringizni yozing:</b>", "feedback_sent": "✅ Xabaringiz adminga yetkazildi.",
        "feedback_error": "❌ Xatolik yuz berdi. Keyinroq urinib ko'ring.", "admin_reply": "👨‍💻 <b>Admin javobi:</b>",
        "choose_lang": "🌐 Interfeys tilini tanlang:", "lang_saved": "✅ Til saqlandi.",
        "db_error": "❌ Server bazasiga ulanishda vaqtinchalik xatolik. Keyinroq urinib ko'ring.",
        "maintenance": "🛠 Bot hozir texnik ishlarda. Keyinroq urinib ko'ring.",
        "too_big": "❌ <b>Hajm {mb} MB dan oshmasligi kerak.</b>",
        "queue_pos": "⏳ <b>Navbatda:</b> {pos}-o'rin", "queue_busy": "Hozir boshqa audio qayta ishlanmoqda.",
        "queue_near": "Navbat sizga yaqin.", "starting": "🚀 AI ishga tushmoqda...",
        "p_download": "Audio yuklanmoqda...", "p_check": "Arxiv tekshirilmoqda...",
        "p_cached": "⚡ Tayyor transkript arxivdan olinmoqda...", "p_archive": "Audio arxivga saqlanmoqda...",
        "p_ai": "AI tahlil qilmoqda...", "p_save": "Transkript arxivlanmoqda...",
        "p_render": "Natija tayyorlanmoqda...", "p_send": "Natija yuborilmoqda...",
        "timeout": "❌ Tahlil juda uzoq davom etdi va to'xtatildi. Kichikroq audio bilan urinib ko'ring.",
        "no_audio": "❌ Faylda ovoz topilmadi yoki uni o'qib bo'lmadi.",
        "error": "❌ Tahlil vaqtida xatolik yuz berdi. Qayta urinib ko'ring.",
        "no_speech": "❌ Audio ichidan nutq topilmadi.",
        "not_found": "Audio topilmadi. Qayta yuboring.", "busy": "Kuting, natija tayyorlanmoqda...",
        "detected": "✅ <b>Matn tayyor!</b> Audio tili: <b>{audio}</b>\n\n🌍 Tarjima kerakmi?",
        "detected_unknown": "✅ <b>Matn tayyor!</b>\n\n🌍 Tarjima kerakmi?",
        "tr_none": "📝 Faqat original", "tr_failed": "⚠️ Tarjima xizmati ishlamadi, faqat original yuborildi.",
        "tr_partial": "⚠️ Ba'zi qatorlar tarjima qilinmadi.",
        "ask_view": ("📄 <b>Matn ko'rinishini tanlang:</b>\n\n⏱ <b>Vaqtlar bilan:</b> har bo'lak [00:15] belgisi bilan.\n"
                     "📖 <b>Yaxlit matn:</b> kitobdek."),
        "view_split": "⏱ Vaqtlar bilan", "view_full": "📖 Yaxlit matn",
        "ask_format": "💾 <b>Natijani qanday olasiz?</b>",
        "fmt_pdf": "📕 PDF hujjat", "fmt_chat": "💬 Chatga xabar", "fmt_html": "🌐 HTML (audio + karaoke)",
        "ready": "✅ Natija tayyor!",
        "l_uz": "O'zbekcha", "l_ru": "Ruscha", "l_en": "Inglizcha", "l_ar": "Arabcha",
    },
    "ru": {
        "welcome": ("👋 <b>Здравствуйте, {name}!</b>\n\n🎙 Добро пожаловать в бот <b>SHodlik AI</b>.\n"
                    "Я превращаю аудио в текст и перевожу его.\n\n"
                    "🚀 <b>Чтобы начать, отправьте голосовое, аудио или видео!</b>"),
        "guide": ("👋 <b>Здравствуйте, {name}!</b>\n\nЯ не понимаю текстовые сообщения, работаю только с аудио и видео.\n\n"
                  "1️⃣ Отправьте голосовое, аудио или видео.\n2️⃣ Выберите перевод, вид и формат.\n"
                  "3️⃣ Результат придёт ответом на ваше аудио."),
        "help": ("📚 <b>Как пользоваться ботом?</b>\n\n1. Отправьте аудио, голосовое или видео.\n"
                 "2. Бот определит язык и переведёт речь в текст.\n3. Выберите язык перевода (или только оригинал).\n"
                 "4. Вид: с таймкодами или сплошным текстом.\n5. Формат: PDF, чат или HTML (аудио + караоке).\n\n"
                 "⚠️ <i>Размер файла — не более {mb} МБ.</i>"),
        "menu_start": "🎧 Начать анализ", "menu_site": "🌐 Открыть сайт", "menu_contact": "👨‍💻 Связаться",
        "menu_help": "ℹ️ Помощь", "menu_lang": "⚙️ Язык",
        "send_audio": "🎙 Отправьте голосовое, аудио или видео.",
        "web_prompt": "Перейти на веб-страницу:", "web_btn": "🌐 Открыть сайт",
        "contact_prompt": "👨‍💻 Чтобы связаться с админом, нажмите кнопку:", "contact_btn": "✍️ Написать админу",
        "write_msg": "📝 <b>Напишите ваше сообщение:</b>", "feedback_sent": "✅ Ваше сообщение доставлено админу.",
        "feedback_error": "❌ Произошла ошибка. Попробуйте позже.", "admin_reply": "👨‍💻 <b>Ответ админа:</b>",
        "choose_lang": "🌐 Выберите язык интерфейса:", "lang_saved": "✅ Язык сохранён.",
        "db_error": "❌ Временная ошибка базы данных. Попробуйте позже.",
        "maintenance": "🛠 Бот на техническом обслуживании. Попробуйте позже.",
        "too_big": "❌ <b>Размер не должен превышать {mb} МБ.</b>",
        "queue_pos": "⏳ <b>В очереди:</b> место {pos}", "queue_busy": "Сейчас обрабатывается другое аудио.",
        "queue_near": "Ваша очередь близко.", "starting": "🚀 AI запускается...",
        "p_download": "Загрузка аудио...", "p_check": "Проверка архива...",
        "p_cached": "⚡ Берём готовый текст из архива...", "p_archive": "Сохраняем аудио в архив...",
        "p_ai": "AI анализирует...", "p_save": "Архивируем текст...",
        "p_render": "Готовим результат...", "p_send": "Отправляем результат...",
        "timeout": "❌ Обработка заняла слишком много времени и остановлена. Попробуйте аудио покороче.",
        "no_audio": "❌ В файле нет звука или его не удалось прочитать.",
        "error": "❌ Ошибка во время обработки. Попробуйте ещё раз.",
        "no_speech": "❌ В аудио не найдена речь.",
        "not_found": "Аудио не найдено. Отправьте заново.", "busy": "Подождите, результат готовится...",
        "detected": "✅ <b>Текст готов!</b> Язык аудио: <b>{audio}</b>\n\n🌍 Нужен перевод?",
        "detected_unknown": "✅ <b>Текст готов!</b>\n\n🌍 Нужен перевод?",
        "tr_none": "📝 Только оригинал", "tr_failed": "⚠️ Сервис перевода не сработал, отправлен только оригинал.",
        "tr_partial": "⚠️ Некоторые строки не переведены.",
        "ask_view": ("📄 <b>Выберите вид текста:</b>\n\n⏱ <b>С таймкодами:</b> каждый фрагмент с меткой [00:15].\n"
                     "📖 <b>Сплошной текст:</b> как в книге."),
        "view_split": "⏱ С таймкодами", "view_full": "📖 Сплошной текст",
        "ask_format": "💾 <b>В каком виде получить результат?</b>",
        "fmt_pdf": "📕 PDF документ", "fmt_chat": "💬 Сообщением в чат", "fmt_html": "🌐 HTML (аудио + караоке)",
        "ready": "✅ Результат готов!",
        "l_uz": "Узбекский", "l_ru": "Русский", "l_en": "Английский", "l_ar": "Арабский",
    },
    "en": {
        "welcome": ("👋 <b>Hello, {name}!</b>\n\n🎙 Welcome to the <b>SHodlik AI</b> bot.\n"
                    "I turn audio into text and translate it.\n\n"
                    "🚀 <b>To start, send a voice message, audio or video!</b>"),
        "guide": ("👋 <b>Hi, {name}!</b>\n\nI don't understand text messages, I only work with audio and video.\n\n"
                  "1️⃣ Send a voice message, audio or video.\n2️⃣ Choose translation, layout and format.\n"
                  "3️⃣ The result arrives as a reply to your audio."),
        "help": ("📚 <b>How to use the bot</b>\n\n1. Send audio, a voice message or a video.\n"
                 "2. The bot detects the language and transcribes it.\n3. Pick a translation language (or original only).\n"
                 "4. Layout: with timestamps or as continuous text.\n5. Format: PDF, chat or HTML (audio + karaoke).\n\n"
                 "⚠️ <i>Files must be {mb} MB or smaller.</i>"),
        "menu_start": "🎧 Start analysis", "menu_site": "🌐 Open website", "menu_contact": "👨‍💻 Contact",
        "menu_help": "ℹ️ Help", "menu_lang": "⚙️ Language",
        "send_audio": "🎙 Send a voice message, audio or video.",
        "web_prompt": "Go to the web page:", "web_btn": "🌐 Open site",
        "contact_prompt": "👨‍💻 Press the button to contact the admin:", "contact_btn": "✍️ Message the admin",
        "write_msg": "📝 <b>Write your message:</b>", "feedback_sent": "✅ Your message was delivered to the admin.",
        "feedback_error": "❌ Something went wrong. Please try later.", "admin_reply": "👨‍💻 <b>Admin reply:</b>",
        "choose_lang": "🌐 Choose the interface language:", "lang_saved": "✅ Language saved.",
        "db_error": "❌ Temporary database error. Please try later.",
        "maintenance": "🛠 The bot is under maintenance. Please try later.",
        "too_big": "❌ <b>The file must be {mb} MB or smaller.</b>",
        "queue_pos": "⏳ <b>In queue:</b> position {pos}", "queue_busy": "Another audio is being processed.",
        "queue_near": "You are next soon.", "starting": "🚀 Starting the AI...",
        "p_download": "Downloading audio...", "p_check": "Checking the archive...",
        "p_cached": "⚡ Loading the saved transcript...", "p_archive": "Saving audio to the archive...",
        "p_ai": "AI is transcribing...", "p_save": "Archiving the transcript...",
        "p_render": "Preparing the result...", "p_send": "Sending the result...",
        "timeout": "❌ Processing took too long and was stopped. Try a shorter audio.",
        "no_audio": "❌ The file has no sound or could not be read.",
        "error": "❌ Something went wrong while processing. Please try again.",
        "no_speech": "❌ No speech found in the audio.",
        "not_found": "Audio not found. Please send it again.", "busy": "Please wait, preparing the result...",
        "detected": "✅ <b>Transcript ready!</b> Audio language: <b>{audio}</b>\n\n🌍 Need a translation?",
        "detected_unknown": "✅ <b>Transcript ready!</b>\n\n🌍 Need a translation?",
        "tr_none": "📝 Original only", "tr_failed": "⚠️ The translation service failed, sending the original only.",
        "tr_partial": "⚠️ Some lines were not translated.",
        "ask_view": ("📄 <b>Choose the layout:</b>\n\n⏱ <b>Timestamps:</b> each part marked like [00:15].\n"
                     "📖 <b>Continuous:</b> reads like a book."),
        "view_split": "⏱ With timestamps", "view_full": "📖 Continuous text",
        "ask_format": "💾 <b>How do you want the result?</b>",
        "fmt_pdf": "📕 PDF document", "fmt_chat": "💬 Chat message", "fmt_html": "🌐 HTML (audio + karaoke)",
        "ready": "✅ Your result is ready!",
        "l_uz": "Uzbek", "l_ru": "Russian", "l_en": "English", "l_ar": "Arabic",
    },
}


def t(lang: str, key: str, **kwargs) -> str:
    table = _STRINGS.get(lang) or _STRINGS[DEFAULT_LANG]
    text = table.get(key) or _STRINGS[DEFAULT_LANG][key]
    text = text.replace("{mb}", str(MAX_MB))
    return text.format(**kwargs) if kwargs else text


def every(key: str) -> set[str]:
    """Tugma matnining barcha tillardagi variantlari (filtrlar uchun)."""
    return {_STRINGS[lang][key] for lang in LANGS}


def translation_choices(source: str | None) -> list[str]:
    """Audio tilining o'zi tarjima tanlovidan olib tashlanadi."""
    return [code for code in TARGETS if code != source]


def get_new_user_admin_msg(full_name, user_id, username, joined_time):
    return (
        f"🆕 <b>YANGI FOYDALANUVCHI QO'SHILDI:</b>\n\n"
        f"👤 <b>Ism:</b> {full_name}\n"
        f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
        f"🔗 <b>Username:</b> {username}\n"
        f"⏰ <b>Vaqt:</b> {joined_time}"
    )


def get_pechat_html(lang, username, bot_username, time_now):
    return f"\n\n<b>{t(lang, 'ready')}</b>\n\n👤 {username}\n🤖 @{bot_username}\n⏰ {time_now}"

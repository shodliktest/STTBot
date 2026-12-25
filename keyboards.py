from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from config import ADMIN_ID
from messages import FLAGS, LANG_BUTTONS, t, translation_choices

# Tugma ranglari (Bot API 9.4). Eski Telegram ilovalarida tugma oddiy ko'rinadi.
BLUE, GREEN, RED = "primary", "success", "danger"

def get_main_menu(uid, lang="uz"):
    kb = ReplyKeyboardBuilder()
    for key in ("menu_start", "menu_site", "menu_contact", "menu_help", "menu_lang"):
        kb.button(text=t(lang, key), style=GREEN if key == "menu_start" else BLUE)
    if uid == ADMIN_ID:
        kb.button(text="🔑 Admin Panel", style=RED)
    kb.adjust(2)
    return kb.as_markup(resize_keyboard=True)

def get_lang_kb():
    kb = InlineKeyboardBuilder()
    for code, label in LANG_BUTTONS.items():
        kb.button(text=label, callback_data=f"lang:{code}", style=BLUE)
    kb.adjust(1)
    return kb.as_markup()

# callback_data: <tur>:<audio xabari ID>:<qiymat> — har bir audio o'z tugmalariga ega
def get_tr_kb(lang, mid, source):
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "tr_none"), callback_data=f"tr:{mid}:orig", style=GREEN)
    for code in translation_choices(source):
        kb.button(text=f"{FLAGS[code]} {t(lang, 'l_' + code)}", callback_data=f"tr:{mid}:{code}", style=BLUE)
    kb.adjust(1)
    return kb.as_markup()

def get_split_kb(lang, mid):
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "view_split"), callback_data=f"v:{mid}:split", style=GREEN)
    kb.button(text=t(lang, "view_full"), callback_data=f"v:{mid}:full", style=BLUE)
    kb.adjust(1)
    return kb.as_markup()

def get_format_kb(lang, mid):
    kb = InlineKeyboardBuilder()
    for fmt in ("pdf", "chat", "html"):
        kb.button(text=t(lang, "fmt_" + fmt), callback_data=f"f:{mid}:{fmt}",
                  style=GREEN if fmt == "pdf" else BLUE)
    kb.adjust(1)
    return kb.as_markup()

def get_admin_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 Statistika", callback_data="adm_stats", style=BLUE)
    kb.button(text="🧠 RAM holati", callback_data="adm_ram", style=BLUE)
    kb.button(text="🌐 Tarjima testi", callback_data="adm_tr", style=GREEN)
    kb.button(text="📋 Userlar Ro'yxati", callback_data="adm_list_menu", style=BLUE)
    kb.button(text="📁 Transkriptlarni ko'rish", callback_data="adm_view_ts", style=BLUE) # YANGI
    kb.button(text="📢 Broadcast (Reklama)", callback_data="adm_bc", style=RED)
    kb.button(text="💾 Zaxira olish", callback_data="adm_backup", style=GREEN)
    kb.button(text="📈 TGStat (Kengaytirilgan)", url="https://shodlikai.github.io/new_3/dastur.html", style=BLUE) # Dashboardga ssilka
    kb.adjust(1)
    return kb.as_markup()

def get_list_format_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="💬 Chatda ko'rish", callback_data="list_chat", style=BLUE)
    kb.button(text="📁 TXT faylida olish", callback_data="list_txt", style=GREEN)
    kb.adjust(2)
    return kb.as_markup()

def get_contact_kb(lang="uz"):
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "contact_btn"), callback_data="msg_to_admin", style=GREEN)
    return kb.as_markup()

# --- YANGI: TRANSKRIPTLAR UCHUN PAGINATION (VARAKLASH) ---
def get_transcripts_pagination_kb(user_id, current_page, total_pages, page_items):
    kb = InlineKeyboardBuilder()
    
    # Raqamli tugmalarni qo'shish (1, 2, 3...)
    buttons = []
    for idx, item in enumerate(page_items):
        # callback_data limiti 64 bayt: hashning faqat boshi yuboriladi
        buttons.append(
            InlineKeyboardBuilder().button(text=f"[{idx+1}]", callback_data=f"ts_sel_{item['id'][:32]}", style=BLUE)
        )
    
    # Raqamlarni bitta qatorga tizish
    for b in buttons: kb.attach(b)
    kb.adjust(len(buttons))
    
    # Oldingi va Keyingi tugmalari
    nav_buttons = []
    if current_page > 1:
        nav_buttons.append(InlineKeyboardBuilder().button(text="⬅️ Oldingi", callback_data=f"ts_pg_{user_id}_{current_page-1}", style=BLUE))
    if current_page < total_pages:
        nav_buttons.append(InlineKeyboardBuilder().button(text="Keyingi ➡️", callback_data=f"ts_pg_{user_id}_{current_page+1}", style=BLUE))
    
    if nav_buttons:
        nav_kb = InlineKeyboardBuilder()
        for nb in nav_buttons: nav_kb.attach(nb)
        nav_kb.adjust(len(nav_buttons))
        kb.attach(nav_kb)
        
    return kb.as_markup()

def get_transcript_format_kb(doc_id):
    kb = InlineKeyboardBuilder()
    kb.button(text="💬 Chatda o'qish", callback_data=f"ts_fmt_chat_{doc_id}", style=BLUE)
    kb.button(text="📕 PDF olish", callback_data=f"ts_fmt_pdf_{doc_id}", style=GREEN)
    kb.button(text="🌐 HTML sahifa", callback_data=f"ts_fmt_html_{doc_id}", style=BLUE)
    kb.adjust(2, 1)
    return kb.as_markup()


def get_user_list_pagination_kb(page: int, fmt: str, has_next: bool = True, has_prev: bool = False):
    kb = InlineKeyboardBuilder()
    if has_prev:
        kb.button(text="⬅️ Oldingi", callback_data=f"users_pg_{page-1}_{fmt}", style=BLUE)
    if has_next:
        kb.button(text="➡️ Keyingi", callback_data=f"users_pg_{page+1}_{fmt}", style=BLUE)
    kb.adjust(2)
    return kb.as_markup()

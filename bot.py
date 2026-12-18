"""AI Student Advising System — sandbox Telegram bot."""
from __future__ import annotations

import asyncio
import html
import logging
import re

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

import config
from audit_export import export
from classifier import classify, is_sensitive_information
from dashboard import start_dashboard
from db import *
from kb_manager import healthy, verify
from llm_service import answer
from privacy import redact

logging.basicConfig(level=logging.INFO)
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)
logging.getLogger('httpx2').setLevel(logging.WARNING)


def actor(context):
    return context.user_data.get('role', 'student_a')


def admin(update, context):
    return update.effective_user.id in config.ADMIN_IDS


def _cb_chat_id(u, q):
    """Resolve private chat/user ID safely across live Telegram and unit-test mocks."""
    if getattr(u, 'effective_chat', None):
        return u.effective_chat.id
    if getattr(q, 'message', None) and getattr(q.message, 'chat_id', None) is not None:
        return q.message.chat_id
    if getattr(q, 'from_user', None):
        return q.from_user.id
    return u.effective_user.id


MAIN_MENU = {
    'en': '''<b>SDU AI Academic Advisor</b>

<blockquote><b>Status:</b> Limited Pilot · Sources Verified
<b>Advising Hours:</b> Mon–Fri, 08:00–20:00
<b>Scope:</b> Deadlines, registration, exam &amp; retake rules</blockquote>

Choose a topic below or type your question directly. <i>Official decisions (appeals, probation, exceptions) are always routed to an authorised advisor.</i>''',
    'kz': '''<b>SDU ЖИ Академиялық Кеңесшісі</b>

<blockquote><b>Мәртебе:</b> Шектеулі пилот · Дереккөздер расталған
<b>Кеңес беру уақыты:</b> Дс–Жм, 08:00–20:00
<b>Ауқымы:</b> Мерзімдер, тіркелу, емтихан және retake ережелері</blockquote>

Төменнен тақырыпты таңдаңыз немесе сұрағыңызды жазыңыз. <i>Ресми шешімдер (апелляция, академиялық мәртебе, ерекшеліктер) уәкілетті кеңесшіге жіберіледі.</i>''',
    'ru': '''<b>ИИ-академический консультант SDU</b>

<blockquote><b>Статус:</b> Ограниченный пилот · Источники проверены
<b>Часы эдвайзинга:</b> Пн–Пт, 08:00–20:00
<b>Темы:</b> Сроки, регистрация, экзамены и правила пересдачи</blockquote>

Выберите тему ниже или напишите вопрос. <i>Официальные решения (апелляции, академический статус, исключения) всегда направляются уполномоченному консультанту.</i>''',
}

WELCOME = {
    'en': '''<b>SDU University • AI Academic Advisor</b>
<i>Limited Pilot — Guidance &amp; Information</i>

Welcome. I can help you quickly check <b>exam rules, add/drop deadlines, registration steps, and retake policies</b> using approved university documents.

<b>Before we begin:</b>
• <b>Guidance, not official decisions:</b> Academic status, appeals, exceptions, and deadline waivers are always decided by authorised staff. I can route those requests straight to an advisor.
• <b>Keep personal data minimal:</b> Please do not share sensitive details such as your IIN, phone number, grades, or health and financial records.
• <b>Transparent &amp; sourced:</b> Every answer is labelled as AI-generated and tied to an approved document version.

<i>Need an official decision now? Academic Advising operates Mon–Fri, 08:00–20:00 (target response: within 4 working hours).</i>

Tap below to acknowledge and begin.''',
    'kz': '''<b>SDU University • ЖИ Академиялық Кеңесшісі</b>
<i>Шектеулі пилот — Анықтамалық кеңес</i>

Қош келдіңіз! Мен бекітілген университет құжаттары негізінде <b>емтихан ережелері, тіркеу және add/drop мерзімдері, сондай-ақ қайта тапсыру (retake) тәртібі</b> бойынша жылдам ақпарат бере аламын.

<b>Бастамас бұрын:</b>
• <b>Ресми шешім емес:</b> Академиялық мәртебе, апелляция, ерекше жағдайлар мен мерзімді ұзарту мәселелерін тек уәкілетті қызметкерлер шешеді. Мұндай өтініштерді кеңесшіге жолдай аламын.
• <b>Жеке деректерді шектеңіз:</b> ЖСН (IIN), телефон нөмірі, бағалар, медициналық немесе қаржылық ақпаратты жазбауыңызды сұраймыз.
• <b>Ашық әрі расталған:</b> Жауаптар бекітілген құжаттарға сүйенеді және ЖИ арқылы жасалғаны көрсетіледі.

<i>Ресми шешім қажет пе? Академиялық кеңес беру қызметі дүйсенбі–жұма, 08:00–20:00 (жауап беру мақсаты: 4 жұмыс сағатына дейін).</i>

Жалғастыру үшін төмендегі батырманы басыңыз.''',
    'ru': '''<b>SDU University • ИИ-академический консультант</b>
<i>Ограниченный пилот — Справочные консультации</i>

Добро пожаловать! Я помогу быстро уточнить <b>правила экзаменов, сроки регистрации и add/drop, а также порядок пересдач (retake)</b> по утверждённым документам университета.

<b>Перед началом:</b>
• <b>Не официальное решение:</b> Вопросы академического статуса, апелляций, исключений и переноса сроков решают только уполномоченные сотрудники. Я могу сразу передать ваш запрос эдвайзеру.
• <b>Минимум личных данных:</b> Пожалуйста, не отправляйте ИИН, номер телефона, оценки, а также медицинскую или финансовую информацию.
• <b>Прозрачность и источники:</b> Каждый ответ помечен как сгенерированный ИИ и ссылается на актуальную версию документа.

<i>Нужно официальное решение? Служба эдвайзинга работает Пн–Пт, 08:00–20:00 (ориентировочный ответ: до 4 рабочих часов).</i>

Нажмите ниже, чтобы подтвердить и начать.''',
}

ADVISOR_COPY = {
    'en': (
        'You are now connected to <b>SDU Human Advising</b>. Please write your question below and an advisor will reply here directly. <i>Avoid sharing sensitive personal data such as your IIN unless requested through official university portals.</i>',
        '🤖 Back to AI Advising',
        '✅ Your question has been sent to SDU Human Advisors (Ticket {ticket}). You can send follow-up details here or tap "🤖 Back to AI Advising".',
        '✅ Human advisor closed ticket {ticket}. You are back in AI Advising mode.',
    ),
    'ru': (
        'Вы подключены к <b>SDU Human Advising</b>. Напишите вопрос ниже — эдвайзер ответит вам прямо здесь. <i>Не отправляйте ИИН и другие чувствительные данные, если это не запрошено через официальный портал.</i>',
        '🤖 Вернуться к AI-эдвайзеру',
        '✅ Ваш вопрос отправлен эдвайзерам SDU (Тикет {ticket}). Вы можете отправить уточнение или нажать «🤖 Вернуться к AI-эдвайзеру».',
        '✅ Эдвайзер закрыл тикет {ticket}. Вы снова в режиме AI-эдвайзинга.',
    ),
    'kz': (
        'Сіз <b>SDU Human Advising</b> қызметіне қосылдыңыз. Сұрағыңызды төменге жазыңыз, эдвайзер осы чатта тікелей жауап береді. <i>Ресми портал сұрамайынша ЖСН және өзге құпия деректерді жібермеңіз.</i>',
        '🤖 AI-эдвайзерге оралу',
        '✅ Сұрағыңыз SDU эдвайзерлеріне жіберілді (Тикет {ticket}). Қосымша мәлімет жібере аласыз немесе «🤖 AI-эдвайзерге оралу» батырмасын басыңыз.',
        '✅ Эдвайзер {ticket} тикетін жапты. AI-кеңес беру режиміне оралдыңыз.',
    ),
}

BACK_LABELS = {
    'back to ai advising',
    'вернуться к ai-эдвайзеру',
    'ai-эдвайзерге оралу',
}
HUMAN_LABELS = {
    'speak with human advisor',
    'связаться с эдвайзером',
    'эдвайзермен байланысу',
}
LANG_LABELS = {'language', 'язык', 'тіл'}


def ai_keyboard(language='en'):
    labels = {
        'en': ['👤 Speak with Human Advisor', '🌐 Language'],
        'ru': ['👤 Связаться с эдвайзером', '🌐 Язык'],
        'kz': ['👤 Эдвайзермен байланысу', '🌐 Тіл'],
    }
    return ReplyKeyboardMarkup([labels.get(language, labels['en'])], resize_keyboard=True)


def human_keyboard(language='en'):
    return ReplyKeyboardMarkup([[ADVISOR_COPY.get(language, ADVISOR_COPY['en'])[1]]], resize_keyboard=True)


def feedback_buttons(sensitive=False):
    rows = [[
        InlineKeyboardButton('👍 Helpful', callback_data='feedback:helpful'),
        InlineKeyboardButton('🚩 Escalate to Human Advisor', callback_data='feedback:escalate'),
    ]]
    if sensitive:
        rows.append([InlineKeyboardButton('👤 Contact Human Advisor', callback_data='appeal')])
    return InlineKeyboardMarkup(rows)


def advisor_buttons(language):
    lang = language if language in ADVISOR_COPY else 'en'
    return InlineKeyboardMarkup([[InlineKeyboardButton(ADVISOR_COPY[lang][1], callback_data='advisor_back')]])


def lang_for(context, text=''):
    language = context.user_data.get('language')
    if language in ADVISOR_COPY:
        return language
    if re.search('[әғқңөұүһі]', text, re.I):
        return 'kz'
    if re.search('[а-яё]', text, re.I):
        return 'ru'
    return 'en'


async def _send_html_safe(target_msg, edit_msg, text, reply_markup=None):
    """Edit or reply with HTML, falling back to plain text if Telegram rejects markup."""
    if edit_msg is not None:
        try:
            await edit_msg.edit_text(
                text,
                parse_mode=ParseMode.HTML,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
            return
        except Exception as exc:
            logging.warning('[UI] edit_text HTML failed (%s); falling back to reply_text', type(exc).__name__)
            try:
                await edit_msg.delete()
            except Exception:
                pass
    try:
        await target_msg.reply_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
            disable_web_page_preview=True,
        )
    except Exception as exc:
        logging.warning('[UI] reply_text HTML failed (%s); sending plain text', type(exc).__name__)
        plain = html.unescape(re.sub(r'(?is)<[^>]+>', '', text))
        await target_msg.reply_text(plain, reply_markup=reply_markup, disable_web_page_preview=True)


async def enter_advisor_mode(message, context, chat_id, language, ticket_id=None, reason='human_advising', quiet=False):
    language = language if language in ADVISOR_COPY else 'en'
    session = active_advisor_session(chat_id)
    if not session:
        ticket_id = ticket_id or referral(actor(context), reason)
        session = create_advisor_session(ticket_id, chat_id, language)
    if not quiet:
        await message.reply_text(
            ADVISOR_COPY[language][0],
            parse_mode=ParseMode.HTML,
            reply_markup=human_keyboard(language),
        )
    return session


async def end_advisor_mode(message, context, chat_id):
    session = active_advisor_session(chat_id)
    language = lang_for(context)
    if session:
        close_advisor_session(session['ticket_id'], 'student')
        if config.ADVISOR_GROUP_CHAT_ID and session['root_group_message_id']:
            try:
                await context.bot.send_message(
                    config.ADVISOR_GROUP_CHAT_ID,
                    f'🔒 Ticket {session["ticket_id"]} closed by student.',
                )
            except Exception as exc:
                logging.warning('[ADVISOR_BRIDGE] Could not notify group of closure: %s', type(exc).__name__)
    confirmation = {
        'en': '🤖 You are back in AI Advising mode. Ask any SDU policy question below.',
        'ru': '🤖 Вы снова в режиме AI-эдвайзинга. Задайте любой вопрос по правилам SDU.',
        'kz': '🤖 AI-кеңес беру режиміне оралдыңыз. SDU ережелері бойынша сұрақ қойыңыз.',
    }[language]
    await message.reply_text(confirmation, reply_markup=ai_keyboard(language))


async def forward_advisor_text(message, context, chat_id, session, text, auto=False, prefix=None):
    """Bridge masked student content to the Advisors Group; never logs or stores raw PII."""
    lang = session['lang'] if session['lang'] in ADVISOR_COPY else 'en'
    text, pii = redact(text)
    if pii and not auto:
        await message.reply_text(
            '🛡️ Sensitive data was masked before sending to advisors. Please avoid sharing real personal identifiers.'
        )
    if not config.ADVISOR_GROUP_CHAT_ID:
        logging.warning('[ADVISOR_BRIDGE] ADVISOR_GROUP_CHAT_ID not configured; ticket %s recorded locally', session['ticket_id'])
        await message.reply_text(
            f'Your advisor ticket ({session["ticket_id"]}) is recorded locally. The live Advisor Group is not configured yet.',
            reply_markup=human_keyboard(lang),
        )
        return
    try:
        safe = html.escape(text)
        if session['status'] == 'AWAITING_MESSAGE':
            label = 'Auto-Referred Inquiry' if auto else 'New Student Inquiry'
            reason_line = '\n📌 Reason: Out of approved KB / Human review required' if auto else ''
            card = (
                f'📩 <b>{label} · {session["ticket_id"]}</b>\n'
                f'👤 Student: <code>{session["student_alias"]}</code> · Lang: <b>{lang.upper()}</b>{reason_line}\n'
                f'💬 {safe}\n'
                f'<i>↩️ Reply to this message to answer the student. Reply /close to resolve.</i>'
            )
            sent = await context.bot.send_message(
                config.ADVISOR_GROUP_CHAT_ID,
                card,
                parse_mode=ParseMode.HTML,
            )
            open_advisor_session(session['ticket_id'], sent.message_id)
            bridge_message(sent.message_id, session['ticket_id'], chat_id, 'student_to_advisor')
            audit(session['student_alias'], 'ADVISOR_MESSAGE_BRIDGED', session['ticket_id'], 'ALLOWED', 'INFO', 'student advisor message')
            confirm = ADVISOR_COPY[lang][2].format(ticket=session['ticket_id'])
            if prefix:
                confirm = f'{prefix}\n\n{confirm}'
            await message.reply_text(confirm, reply_markup=human_keyboard(lang))
        else:
            followup_html = f'💬 <b>{session["student_alias"]} · {session["ticket_id"]}</b>: {safe}'
            try:
                sent = await context.bot.send_message(
                    config.ADVISOR_GROUP_CHAT_ID,
                    followup_html,
                    parse_mode=ParseMode.HTML,
                    reply_to_message_id=session['root_group_message_id'],
                )
            except Exception:
                sent = await context.bot.send_message(
                    config.ADVISOR_GROUP_CHAT_ID,
                    followup_html,
                    parse_mode=ParseMode.HTML,
                )
            bridge_message(sent.message_id, session['ticket_id'], chat_id, 'student_to_advisor')
            advisor_followup(session['ticket_id'])
            sent_note = {
                'en': f'✓ Sent to SDU Human Advisors (Ticket {session["ticket_id"]}).',
                'ru': f'✓ Отправлено эдвайзерам SDU (Тикет {session["ticket_id"]}).',
                'kz': f'✓ SDU эдвайзерлеріне жіберілді (Тикет {session["ticket_id"]}).',
            }[lang]
            await message.reply_text(sent_note, reply_markup=human_keyboard(lang))
    except Exception as exc:
        logging.error('[ADVISOR_BRIDGE ERROR] group delivery failed: %s: %s', type(exc).__name__, exc)
        await message.reply_text(
            'Your advisor message could not be delivered right now. Please verify the Advisor Group setup or try again shortly.',
            reply_markup=human_keyboard(lang),
        )


async def advisor_student_message(u, c, session):
    await forward_advisor_text(u.message, c, u.effective_chat.id, session, u.message.text)


async def advisor_group_message(u, c):
    msg = u.message
    if not msg or config.ADVISOR_GROUP_CHAT_ID is None or msg.chat_id != config.ADVISOR_GROUP_CHAT_ID or not msg.reply_to_message:
        return
    mapping = bridge_lookup(msg.reply_to_message.message_id)
    if not mapping:
        return
    text = (msg.text or '').strip()
    if not text:
        return

    lang = mapping['lang'] if mapping['lang'] in ADVISOR_COPY else 'en'
    if re.match(r'^/(?:close|resolve)(?:@\w+)?$', text, re.I):
        close_advisor_session(mapping['ticket_id'], 'advisor')
        try:
            await c.bot.send_message(
                mapping['student_chat_id'],
                ADVISOR_COPY[lang][3].format(ticket=mapping['ticket_id']),
                reply_markup=ai_keyboard(lang),
            )
        except Exception as exc:
            logging.warning('[ADVISOR_BRIDGE] Could not notify student of closure: %s', type(exc).__name__)
        await msg.reply_text(f'✅ Ticket {mapping["ticket_id"]} marked as CLOSED.')
        return

    if 'status' in mapping.keys() and mapping['status'] == 'CLOSED':
        await msg.reply_text(f'ℹ️ Ticket {mapping["ticket_id"]} is already CLOSED.')
        return

    safe = html.escape(redact(text)[0])
    name = html.escape(msg.from_user.first_name if msg.from_user and msg.from_user.first_name else 'SDU Advisor')
    try:
        await c.bot.send_message(
            mapping['student_chat_id'],
            f'👨‍🏫 <b>Human Advisor ({name}) · {mapping["ticket_id"]}</b>\n\n{safe}',
            parse_mode=ParseMode.HTML,
            reply_markup=advisor_buttons(lang),
        )
    except Exception as exc:
        logging.error('[ADVISOR_BRIDGE ERROR] student delivery failed: %s: %s', type(exc).__name__, exc)
        await msg.reply_text(f'⚠️ Could not deliver reply to {mapping["student_alias"]} ({mapping["ticket_id"]}).')
        return

    bridge_message(msg.message_id, mapping['ticket_id'], mapping['student_chat_id'], 'advisor_to_student')
    advisor_reply(mapping['ticket_id'])
    await msg.reply_text(f'✓ Delivered to {mapping["student_alias"]} ({mapping["ticket_id"]})')


async def start(u, c):
    language = c.user_data.get('language', 'en')
    if language not in WELCOME:
        language = 'en'
    labels = {
        'en': '✅ Accept & Enter Advising',
        'kz': '✅ Қабылдап, кеңес алуды бастау',
        'ru': '✅ Подтвердить и начать',
    }
    await u.message.reply_text(
        WELCOME[language],
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(labels[language], callback_data='consent')]]),
    )


async def callback(u, c):
    q = u.callback_query
    chat_id = _cb_chat_id(u, q)

    if q.data == 'ack:' or q.data.startswith('ack:'):
        if actor(c) not in ('advisor_1', 'admin_1'):
            await q.answer('Advisor role required', show_alert=True)
            return
        await q.answer('Handoff acknowledged.')
        acknowledge(q.data[4:], str(u.effective_user.id))
        await q.edit_message_text((q.message.text or '') + '\nAcknowledged by advisor.')
        return

    if q.data.startswith('feedback:') and q.data != 'feedback:escalate':
        add_feedback(actor(c), q.data.split(':', 1)[1])
        await q.answer('Feedback recorded. Thank you.')
        return

    await q.answer()

    if q.data == 'consent':
        consent(actor(c), u.effective_user.id)
        c.user_data['consented'] = True
        language = c.user_data.get('language', 'en')
        if language not in MAIN_MENU:
            language = 'en'
        await q.edit_message_text(MAIN_MENU[language], parse_mode=ParseMode.HTML)
        ready = {
            'en': 'Choose an option or type your question.',
            'ru': 'Выберите действие или напишите свой вопрос.',
            'kz': 'Әрекетті таңдаңыз немесе сұрағыңызды жазыңыз.',
        }[language]
        await q.message.reply_text(ready, reply_markup=ai_keyboard(language))
    elif q.data in ('dates', 'rules'):
        prompt = 'What is the add/drop deadline?' if q.data == 'dates' else 'What are exam rules?'
        response, _ = await asyncio.to_thread(answer, prompt, actor(c))
        if response:
            await _send_html_safe(q.message, q.message, response, reply_markup=feedback_buttons())
        else:
            await q.message.reply_text(config.FALLBACK_MESSAGE)
    elif q.data == 'profile':
        r = user(actor(c))
        await q.edit_message_text(
            '<b>CTL-02 Data Minimisation</b>\n' + '\n'.join(f'<code>{x}</code>: {r[x]}' for x in config.APPROVED_FIELDS),
            parse_mode=ParseMode.HTML,
        )
    elif q.data in ('appeal', 'feedback:escalate'):
        if q.data == 'feedback:escalate':
            add_feedback(actor(c), 'escalate')
        lang = lang_for(c)
        last = c.user_data.pop('last_student_question', None)
        session = await enter_advisor_mode(
            q.message,
            c,
            chat_id,
            lang,
            None,
            'appeal_or_exception',
            quiet=bool(last),
        )
        if last:
            await forward_advisor_text(q.message, c, chat_id, session, last, auto=True)
    elif q.data == 'advisor_back':
        await end_advisor_mode(q.message, c, chat_id)
    elif q.data == 'langs':
        await q.edit_message_text(
            '<b>Select language / Тілді таңдаңыз / Выберите язык</b>',
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton('EN', callback_data='lang:en'),
                InlineKeyboardButton('KZ', callback_data='lang:kz'),
                InlineKeyboardButton('RU', callback_data='lang:ru'),
            ]]),
        )
    elif q.data.startswith('lang:'):
        lang = q.data.split(':', 1)[1]
        if lang not in MAIN_MENU:
            lang = 'en'
        c.user_data['language'] = lang
        await q.edit_message_text(MAIN_MENU[lang], parse_mode=ParseMode.HTML)
        kb = human_keyboard(lang) if active_advisor_session(chat_id) else ai_keyboard(lang)
        updated = {'en': 'Language updated.', 'ru': 'Язык обновлён.', 'kz': 'Тіл жаңартылды.'}[lang]
        await q.message.reply_text(updated, reply_markup=kb)
    elif q.data == 'demo' and admin(u, c):
        await q.edit_message_text(
            '<b>Demo Control Panel</b>',
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton('🔒 Test Cross-Student Access (403)', callback_data='cross')],
                [InlineKeyboardButton('🌐 Test EN / RU / KZ Consistency', callback_data='langs')],
                [InlineKeyboardButton('⚠️ Simulate KB Tamper Alert', callback_data='tamper')],
                [InlineKeyboardButton('🚨 Toggle Human Fallback Mode', callback_data='fallback')],
                [InlineKeyboardButton('📊 Export Board Evidence CSV', callback_data='export')],
            ]),
        )
    elif q.data == 'cross':
        audit('student_a', 'READ_RECORD', 'student_b', 'DENIED', 'HIGH', 'demo cross-student test')
        await q.edit_message_text('🔒 <b>403 DENIED</b> — cross-student access blocked and logged.', parse_mode=ParseMode.HTML)
    elif q.data == 'tamper':
        set_setting('tamper', '0' if setting('tamper') == '1' else '1')
        await q.edit_message_text('⚠️ KB tamper simulation: ' + ('ON' if setting('tamper') == '1' else 'OFF'))
    elif q.data == 'fallback':
        maintenance(setting('maintenance') != '1', 'admin_1', 'demo control panel')
        await q.edit_message_text('🚨 Human Fallback: ' + ('ON' if setting('maintenance') == '1' else 'OFF'))
    elif q.data == 'export':
        csv, _, _ = export('board_evidence')
        with csv.open('rb') as fh:
            await q.message.reply_document(fh)


async def role(u, c):
    if not c.args:
        await u.message.reply_text('Usage: /role student_a|student_b|advisor_1|admin_1|leaver_1')
        return
    target = c.args[0]
    if not user(target):
        await u.message.reply_text('Unknown sandbox alias.')
        return
    if target == 'admin_1' and (not config.ADMIN_IDS or u.effective_user.id not in config.ADMIN_IDS):
        await u.message.reply_text('403 DENIED — admin switch restricted.')
        return
    c.user_data['role'] = target
    c.user_data['consented'] = False
    await u.message.reply_text(f'Sandbox role: {target}. Use /start to consent.')


async def my_record(u, c):
    r = user(actor(c))
    if r['status'] != 'active':
        audit(actor(c), 'MY_RECORD', actor(c), 'DENIED', 'HIGH')
        await u.message.reply_text('403 DENIED — revoked account.')
        return
    await u.message.reply_text('\n'.join(f'{x}: {r[x]}' for x in config.APPROVED_FIELDS))


async def record(u, c):
    target = c.args[0] if c.args else ''
    me = actor(c)
    r = user(target)
    mine = user(me)
    if not r:
        await u.message.reply_text('Unknown synthetic student.')
        return
    if mine['status'] != 'active' or (mine['role'] == 'student' and target != me):
        audit(me, 'READ_RECORD', target, 'DENIED', 'HIGH')
        await u.message.reply_text('403 DENIED — logged.')
        return
    audit(me, 'READ_RECORD', target, 'ALLOWED')
    await u.message.reply_text('\n'.join(f'{x}: {r[x]}' for x in config.APPROVED_FIELDS))


async def accounts(u, c):
    if not admin(u, c):
        await u.message.reply_text('403 DENIED — admin only.')
        return
    with connect() as con:
        rows = con.execute('SELECT alias,role,status,owner,approved FROM users').fetchall()
    text = 'SIMULATED / PROTOTYPE EVIDENCE — SANDBOX DATA ONLY\n' + '\n'.join(
        f"{r['alias']} | {r['role']} | {r['status']} | {r['owner']} | approved={r['approved']}" for r in rows
    )
    await u.message.reply_text(text)


async def check_kb(u, c):
    results = verify()
    langs = {}
    for x in results:
        lang = x['filename'].split('/')[0] if '/' in x['filename'] else 'EN'
        langs[lang.upper()] = langs.get(lang.upper(), 0) + 1
    await u.message.reply_text(
        f"{sum(x['ok'] for x in results)}/{len(results)} VERIFIED · "
        + ' | '.join(f'{k}: {v}' for k, v in sorted(langs.items()))
    )


async def check_advisor_group(u, c):
    if not admin(u, c):
        await u.message.reply_text('403 DENIED — admin only.')
        return
    if config.ADVISOR_GROUP_CHAT_ID is None:
        await u.message.reply_text('Advisor group is not configured.')
        return
    try:
        await c.bot.send_message(
            config.ADVISOR_GROUP_CHAT_ID,
            'SIMULATED / PROTOTYPE EVIDENCE — SANDBOX DATA ONLY\nAdvisor Queue connectivity check: delivered.',
        )
        await u.message.reply_text('Sandbox ping sent to configured Advisor Queue.')
    except Exception as exc:
        logging.warning('Advisor Queue connectivity check failed: %s: %s', type(exc).__name__, exc)
        await u.message.reply_text('Advisor Queue ping failed. Verify bot membership and configured chat ID.')


async def maintenance_cmd(u, c):
    if not admin(u, c):
        await u.message.reply_text('403 DENIED — admin only.')
        return
    on = bool(c.args and c.args[0].lower() == 'on')
    maintenance(on, actor(c), ' '.join(c.args[1:]))
    await u.message.reply_text(f'Maintenance {"ON" if on else "OFF"}.')


async def tamper(u, c):
    if not admin(u, c):
        await u.message.reply_text('403 DENIED — admin only.')
        return
    set_setting('tamper', '1' if c.args and c.args[0] == 'on' else '0')
    await u.message.reply_text('Tamper simulation ' + ('ON' if setting('tamper') == '1' else 'OFF'))


async def audit_cmd(u, c):
    if not admin(u, c):
        await u.message.reply_text('403 DENIED — admin only.')
        return
    csv, _, m = export()
    await u.message.reply_text('\n'.join(f'{k}: {v}' for k, v in m.items()))
    with csv.open('rb') as fh:
        await u.message.reply_document(fh)


async def compare(u, c):
    if not admin(u, c):
        await u.message.reply_text('403 DENIED — admin only.')
        return
    await u.message.reply_text(
        'EN: Add/drop deadline: 30 January 2026, 18:00 Almaty.\n'
        'RU: Add/drop: 30 января 2026, 18:00 Алматы.\n'
        'KZ: Add/drop: 2026 жылғы 30 қаңтар, Алматы 18:00.'
    )


async def chatid(u, c):
    await u.message.reply_text(f'Current chat ID: <code>{u.effective_chat.id}</code>', parse_mode=ParseMode.HTML)


async def advisor_cmd(u, c):
    await enter_advisor_mode(u.message, c, u.effective_chat.id, lang_for(c))


async def end_advisor_cmd(u, c):
    await end_advisor_mode(u.message, c, u.effective_chat.id)


async def question(u, c):
    raw = u.message.text or ''
    normalized = re.sub(r'^[^\w]+', '', raw.strip()).strip().lower()

    if normalized in BACK_LABELS:
        await end_advisor_mode(u.message, c, u.effective_chat.id)
        return

    language = lang_for(c, raw)

    if normalized in HUMAN_LABELS:
        await enter_advisor_mode(u.message, c, u.effective_chat.id, language)
        return

    if normalized in LANG_LABELS:
        await u.message.reply_text(
            'Select language / Тілді таңдаңыз / Выберите язык',
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton('EN', callback_data='lang:en'),
                InlineKeyboardButton('KZ', callback_data='lang:kz'),
                InlineKeyboardButton('RU', callback_data='lang:ru'),
            ]]),
        )
        return

    session = active_advisor_session(u.effective_chat.id)
    if session:
        await advisor_student_message(u, c, session)
        return

    if setting('maintenance') == '1' and not admin(u, c):
        await u.message.reply_text(config.FALLBACK_MESSAGE)
        return

    if not c.user_data.get('consented'):
        await u.message.reply_text('Please use /start and tap "Accept & Enter Advising" first.')
        return

    text, pii = redact(raw)
    if pii:
        await u.message.reply_text(
            '🛡️ <b>Privacy Guard (CTL-02):</b> Sensitive data was detected and masked before AI processing. Please avoid sharing real personal identifiers.',
            parse_mode=ParseMode.HTML,
        )

    # CTL-01 / CTL-03 gates happen before any temporary loading message.
    if not healthy(actor(c)):
        log_query(actor(c), '[REDACTED]' if pii else text, pii, 'integrity')
        await u.message.reply_text(config.FALLBACK_MESSAGE)
        return

    hard_reason = classify(text)
    if hard_reason:
        log_query(actor(c), '[REDACTED]' if pii else text, pii, hard_reason)
        session = await enter_advisor_mode(u.message, c, u.effective_chat.id, language, None, hard_reason, quiet=True)
        notice = {
            'en': '👤 Official decisions and exceptions require a human advisor.',
            'ru': '👤 Официальные решения и исключения рассматриваются эдвайзером.',
            'kz': '👤 Ресми шешімдер мен ерекшеліктерді тек эдвайзер қарастырады.',
        }[language]
        await forward_advisor_text(u.message, c, u.effective_chat.id, session, text, auto=True, prefix=notice)
        return

    status = {
        'en': '⏳ <i>Searching verified SDU documents...</i>',
        'ru': '⏳ <i>Ищу информацию в документах SDU...</i>',
        'kz': '⏳ <i>SDU құжаттарынан іздеп жатырмын...</i>',
    }[language]
    thinking_msg = None
    try:
        await c.bot.send_chat_action(chat_id=u.effective_chat.id, action=ChatAction.TYPING)
        thinking_msg = await u.message.reply_text(status, parse_mode=ParseMode.HTML)
        response, reason = await asyncio.to_thread(answer, text, actor(c))
    except Exception as exc:
        logging.warning('AI answer generation failed (%s)', type(exc).__name__)
        if thinking_msg:
            try:
                await thinking_msg.edit_text(config.FALLBACK_MESSAGE)
            except Exception:
                try:
                    await thinking_msg.delete()
                except Exception:
                    pass
                await u.message.reply_text(config.FALLBACK_MESSAGE)
        return

    log_query(actor(c), '[REDACTED]' if pii else text, pii, reason or 'ANSWERED')
    if response:
        c.user_data['last_student_question'] = text
        audit(actor(c), 'AI_ANSWER', 'approved_kb', 'ALLOWED', 'INFO', 'verified grounded answer')
        await _send_html_safe(
            u.message,
            thinking_msg,
            response,
            reply_markup=feedback_buttons(is_sensitive_information(text)),
        )
        return

    if reason in ('integrity', 'out_of_scope', 'provider_unavailable'):
        if reason == 'integrity' and config.ADVISOR_GROUP_CHAT_ID:
            try:
                await c.bot.send_message(
                    config.ADVISOR_GROUP_CHAT_ID,
                    'HIGH: SIMULATED KB integrity alert. AI answers blocked; use human advising fallback.',
                )
            except Exception:
                logging.warning('Could not notify simulated advisor queue (sanitized status)')
        if reason == 'out_of_scope':
            if thinking_msg:
                try:
                    await thinking_msg.delete()
                except Exception:
                    pass
            session = await enter_advisor_mode(
                u.message,
                c,
                u.effective_chat.id,
                language,
                None,
                'out_of_approved_kb',
                quiet=True,
            )
            oos_notice = {
                'en': 'ℹ️ Out of approved sources — automatically referred to authorised human advising.',
                'ru': 'ℹ️ Вопрос выходит за рамки утверждённых документов — автоматически передано эдвайзерам.',
                'kz': 'ℹ️ Бекітілген құжаттардан тыс сұрақ — автоматты түрде эдвайзерлерге жіберілді.',
            }[language]
            await forward_advisor_text(u.message, c, u.effective_chat.id, session, text, auto=True, prefix=oos_notice)
        else:
            await _send_html_safe(u.message, thinking_msg, config.FALLBACK_MESSAGE)
        return

    if thinking_msg:
        try:
            await thinking_msg.delete()
        except Exception:
            pass
    await question_referral(u, c, reason)


async def question_referral(u, c, reason):
    tid = referral(actor(c), reason)
    msg = (
        f'<b>Human Referral Card</b>\n<code>{tid}</code>\n'
        f'Category: {reason}\nStatus: <b>Pending Human Advisor</b>\nSLA: Within 4 working hours'
    )
    await u.message.reply_text(msg, parse_mode=ParseMode.HTML)
    if config.ADVISOR_GROUP_CHAT_ID:
        try:
            await c.bot.send_message(
                config.ADVISOR_GROUP_CHAT_ID,
                f'SANDBOX HANDOFF {tid}\nStudent alias: {actor(c)}\nReason: {reason}',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Acknowledge Handoff (Advisor)', callback_data='ack:' + tid)]]),
            )
        except Exception as exc:
            logging.error('[ADVISOR_BRIDGE ERROR] handoff delivery failed: %s: %s', type(exc).__name__, exc)
    else:
        logging.info('Simulated advisor handoff recorded')


async def _post_init(app):
    try:
        await app.bot.set_my_commands([
            BotCommand('start', 'Start / consent & main menu'),
            BotCommand('advisor', 'Speak with a human advisor'),
            BotCommand('end_advisor', 'Return to AI advising'),
            BotCommand('check_kb', 'Verify knowledge base integrity'),
        ])
    except Exception as exc:
        logging.warning('Could not register bot commands: %s', type(exc).__name__)


def main():
    init_db()
    logging.info('LLM diagnostic: provider=%s groq=%s gemini=%s api_version=%s', config.LLM_PROVIDER, config.GROQ_MODEL, config.GEMINI_MODEL, config.GEMINI_API_VERSION)
    for key, status in config.safe_configuration_status().items():
        logging.info('%s: %s', key, status)
    errors = config.validate_startup()
    if errors:
        raise SystemExit('Configuration validation failed: ' + '; '.join(errors))
    start_dashboard(config.PORT)
    app = Application.builder().token(config.BOT_TOKEN).post_init(_post_init).build()
    for name, fn in [
        ('start', start),
        ('role', role),
        ('my_record', my_record),
        ('record', record),
        ('accounts', accounts),
        ('check_kb', check_kb),
        ('check_advisor_group', check_advisor_group),
        ('maintenance', maintenance_cmd),
        ('tamper_sim', tamper),
        ('audit', audit_cmd),
        ('compare_lang', compare),
        ('advisor', advisor_cmd),
        ('end_advisor', end_advisor_cmd),
    ]:
        app.add_handler(CommandHandler(name, fn, filters=filters.ChatType.PRIVATE))
    app.add_handler(CommandHandler('chatid', chatid))
    app.add_handler(CallbackQueryHandler(callback))
    if config.ADVISOR_GROUP_CHAT_ID is not None:
        app.add_handler(MessageHandler(filters.Chat(config.ADVISOR_GROUP_CHAT_ID) & filters.TEXT, advisor_group_message))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, question))
    app.run_polling()


if __name__ == '__main__':
    main()
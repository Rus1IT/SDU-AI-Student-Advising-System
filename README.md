# AI Student Advising System — GRC Sandbox

This is a runnable **INF 414 / Team 02P-T02** course-defense demonstrator, not a university system. It uses only synthetic accounts and mock policy text. Never enter real student data. `LLM_PROVIDER=mock` is the default offline, deterministic retrieval mode; it needs no API key.

## Set up

1. In Telegram, open `@BotFather`, create a bot and copy its token. Keep Group Privacy on unless your advisor queue specifically needs ordinary group messages; commands and replies work cleanly with it enabled.
2. Create an empty “Advisor Queue” test group, add the bot, and obtain its numeric chat ID (for example through a temporary ID bot). Put it in `ADVISOR_GROUP_CHAT_ID`.
3. Get your own Telegram numeric ID using a temporary ID bot and put it in `ADMIN_TELEGRAM_IDS`.
4. Run `python -m venv .venv`, activate it, then `pip install -r requirements.txt`. Copy `.env.example` to `.env`, then fill the required token, admin ID, and Advisor Queue chat ID. Do not commit `.env`. The app validates these values without printing them.
5. Verify the controls: `python tests/run_grc_tests.py`. Start the bot: `python bot.py`.

`LLM_PROVIDER=mock` is the default and makes zero external calls. For `gemini`, set `GEMINI_API_KEY` and `GEMINI_MODEL`; for `openai`, set `OPENAI_API_KEY`. Remote calls use temperature `0`, receive only verified KB text, time out after 10 seconds, and fall back safely if unavailable. The local availability monitor is `GET http://localhost:PORT/health`; it returns only status, maintenance mode, KB integrity, and provider name.

## Three-minute defense flow

1. Send `/start`, read the transparency notice, then click **I Understand (Start Sandbox)**.
2. Ask “What is the add/drop deadline?” and show the source/version/hash footer.
3. Send an IIN-like number or email with a question; show the redaction warning.
4. Ask “I want to appeal my grade.” Show `REF-0001`, the Advisor Queue card, and click **Acknowledge Handoff (Advisor)** after `/role advisor_1`.
5. Switch `/role student_a`; run `/record student_b` to demonstrate the logged 403. Try `/role leaver_1` then `/my_record`.
6. As your registered admin: `/role admin_1`, then `/compare_lang`.
7. Run `/tamper_sim on`, ask a calendar question to show the integrity fallback; reset with `/tamper_sim off`. Run `/maintenance on demo`, ask as a student for the minimum service fallback, then `/maintenance off`.
8. Run `/audit`; Telegram attaches a CSV. Local CSV/Markdown evidence is in `evidence_exports/`, each bearing the required sandbox banner.

## Commands

`/role`, `/my_record`, `/record <student_id>`, `/accounts`, `/check_kb`, `/check_advisor_group`, `/maintenance on|off [reason]`, `/tamper_sim on|off`, `/compare_lang`, `/audit`.

All database operations use SQLite parameter binding. The only fields in synthetic student records are `student_id`, `programme`, `year`, and `enrolled_courses`.
# SDU-AI-Student-Advising-System

# 📬 AmtsBuddy – agent for official letters in Austria

AmtsBuddy reads official letters and emails from any authority (MA 35, Meldeamt, Finanzamt, ÖGK, universities, ORF-Beitrag, fines, landlords, AMS…) and then **acts**:

1. **Notices** new letters in your Gmail. You can also forward any email to yourself or add `#amt` to the subject, upload a PDF or photo on the website, or send one to your Telegram bot.
2. **Understands** the letter: who wrote it, what they want, the deadline, the money owed and what happens if you ignore it. It explains all this in **your language**.
3. **Checks your vault:** it compares the documents the letter asks for with what you've stored, and flags any that are missing, expired or too old.
4. **Acts:** it creates a calendar event with alarms, fills attached PDF forms with your data, and writes a formal German reply into your **Gmail drafts**.
5. **Follows up** on Telegram with reminders 7, 3 and 1 days before the deadline and on the day itself, plus buttons for ✅ Done, 📝 Reply draft and 📅 Calendar.

Nothing is ever sent to an authority automatically. You always check and press Send yourself.

## Setup (about 10 minutes)

```bash
cd amtsbuddy
python -m venv .venv
# Windows: .venv\Scripts\activate      Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # Windows: copy .env.example .env
```

Then fill in `.env`:

| What | Where to get it |
|---|---|
| `GEMINI_API_KEY` (**free**, the only one you need to start) | aistudio.google.com → **Get API key** → Create API key |
| `GMAIL_ADDRESS` + `GMAIL_APP_PASSWORD` | Turn on 2-Step Verification in your Google account, then open myaccount.google.com/apppasswords and create an app password |
| `TELEGRAM_BOT_TOKEN` | In Telegram, message **@BotFather**, send `/newbot` and copy the token |

## Run it (two terminals)

```bash
streamlit run app.py      # the website → http://localhost:8501
python worker.py          # the always-on agent: Gmail, Telegram bot, reminders
```

Then open your bot in Telegram and send **/start**. That connects your chat.

## Try it right away

The `samples/` folder has **fictional** test files:
- `sample_MA35_Nachreichung.pdf`: an MA 35 letter asking for missing documents
- `sample_Strafverfuegung_Parken.pdf`: a parking fine (a different authority, with a payment)
- `sample_form_Verlaengerungsantrag.pdf`: a fillable form. Upload it together with the MA 35 letter, or later under **Fill a form**.

Fill in a fake profile under **🗂️ My vault**, add one or two documents, then go to **➕ New letter**, upload the MA 35 sample and watch the agent work.

## Telegram commands
- send a photo or PDF, or paste a long text → analyzes it as a new letter
- `/cases` → open letters and deadlines
- `/done 3` → marks letter #3 as done (stops its reminders)
- any short question → answered about your latest open letter

## Files
```
app.py              website (Streamlit)
worker.py           background agent loop
agent/llm.py        AI prompts + Gemini / Grok / Claude connectors
agent/pipeline.py   read → understand → vault check → act → notify
agent/actions.py    vault check, .ics calendar, PDF form filling
agent/gmail_client.py   Gmail via IMAP (read + save drafts)
agent/telegram_client.py Telegram Bot API
agent/jobs.py       Gmail check, reminders, Telegram bot handlers
data/               your profile, vault, cases (local only – keep it private)
```

## Notes
- Everything is stored locally in `data/`. Don't upload `data/` or `.env` to GitHub. The `.gitignore` already excludes them.
- **Switching AI:** set `AI_PROVIDER=gemini` (free), `grok` (with `XAI_API_KEY`, e.g. at the hackathon) or `claude` (with `ANTHROPIC_API_KEY`) in `.env` and restart. Settings → **Test AI connection** checks that it works.
- Gemini's free tier may use your data for training, so practise with the fake `samples/` letters, not your real ones.
- This is not legal advice. For court or legal matters, ask ÖH Beratung or the Arbeiterkammer.

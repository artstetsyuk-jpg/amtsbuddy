"""
The always-on part of the agent. Run it in a second terminal next to the website:

    python worker.py

It (1) answers your Telegram bot, (2) checks Gmail every few minutes,
(3) sends deadline reminders. Stop with Ctrl+C.
"""
import time
from datetime import datetime

from agent import config, jobs, telegram_client as tg


def log(text):
    print(f"[{datetime.now():%H:%M:%S}] {text}", flush=True)


def main():
    log("AmtsBuddy worker started.")
    log(f"Telegram: {'on' if tg.enabled() else 'OFF (no TELEGRAM_BOT_TOKEN)'} | "
        f"Gmail: {'on' if config.GMAIL_APP_PASSWORD else 'OFF (no GMAIL_APP_PASSWORD)'}")
    if tg.enabled() and not tg.chat_id():
        log("👉 Open your bot in Telegram and send /start to connect it.")
    last_gmail = 0
    last_reminders = 0
    while True:
        try:
            if config.GMAIL_APP_PASSWORD and time.time() - last_gmail > config.GMAIL_CHECK_MINUTES * 60:
                last_gmail = time.time()
                log("Checking Gmail…")
                n = jobs.check_gmail(log=log)
                log(f"Gmail: {n} new letter(s).")
            if time.time() - last_reminders > 600:
                last_reminders = time.time()
                n = jobs.check_reminders(log=log)
                if n:
                    log(f"Sent {n} reminder(s).")
            if tg.enabled():
                jobs.poll_telegram(log=log, timeout=25)
            else:
                time.sleep(30)
        except KeyboardInterrupt:
            log("Bye.")
            break
        except Exception as e:
            log(f"Error: {e}")
            time.sleep(10)


if __name__ == "__main__":
    main()

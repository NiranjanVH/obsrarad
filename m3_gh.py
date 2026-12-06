import os
import requests


def send_telegram_signal(
    message_text: str,
    token: str | None = None,
    chat_id: str | int | None = None,
) -> dict:
    bot_token = token or os.getenv("TELEGRAM_BOT_TOKEN") or "9253497927:AAFi09kMp8L8-18rjY72CODCSCi9P0aNW5U"
    target_chat_id = chat_id or os.getenv("TELEGRAM_CHAT_ID") or "8970361774"

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    cleaned_lines = []

    for line in message_text.splitlines():
        line_stripped = line.strip()
        if not line_stripped or "NEW GEMINI RESPONSE OUTPUT" in line_stripped or "================" in line_stripped:
            continue
        if ":" in line_stripped:
            key, value = line_stripped.split(":", 1)
            cleaned_lines.append(f"<b>{key.strip()}:</b> {value.strip()}")
        else:
            cleaned_lines.append(line_stripped)

    formatted_message = "<b>📊 ZEC/USDT Trade Signal</b>\n\n" + "\n".join(cleaned_lines)
    response = requests.post(
        url,
        json={"chat_id": target_chat_id, "text": formatted_message, "parse_mode": "HTML"},
        timeout=15,
    )
    return response.json()

import json
import os
import re
import urllib.parse
import urllib.request
import gspread
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets",
]


def format_size(size_bytes):
    if size_bytes is None:
        return "0 B"
    size_bytes = int(size_bytes)
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024**2:
        return f"{size_bytes / 1024:.2f} KB"
    elif size_bytes < 1024**3:
        return f"{size_bytes / (1024 ** 2):.2f} MB"
    else:
        return f"{size_bytes / (1024 ** 3):.2f} GB"


def parse_subtitle_filename(filename):
    """
    උදා: '#Cult (2026) English Subtitle.srt'
    -> name: '#Cult (2026)'
    -> language: 'English'
    """
    year_match = re.search(r"^(.*?\(\d{4}\))", filename)
    if year_match:
        movie_name = year_match.group(1).strip()
        remainder = filename[year_match.end() :]
    else:
        base_name = os.path.splitext(filename)[0]
        movie_name = base_name.strip()
        remainder = ""

    lang_match = re.search(r"\b(Sinhala|English)\b", remainder, re.IGNORECASE)
    if lang_match:
        language = lang_match.group(1).capitalize()
    else:
        lang_fallback = re.search(r"\b(Sinhala|English)\b", filename, re.IGNORECASE)
        language = lang_fallback.group(1).capitalize() if lang_fallback else "Unknown"

    return movie_name, language


def send_telegram_message(bot_token, chat_id, text):
    if not bot_token or not chat_id:
        print("Telegram credentials missing; skipping notification.")
        return

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def main():
    creds_json = json.loads(os.environ["GCP_CREDENTIALS"])
    folder_id = os.environ["DRIVE_FOLDER_ID"]
    sheet_id = os.environ["SHEET_ID"]
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")

    creds = Credentials.from_service_account_info(creds_json, scopes=SCOPES)
    drive_service = build("drive", "v3", credentials=creds)
    gc = gspread.authorize(creds)

    ws = gc.open_by_key(sheet_id).sheet1
    existing_values = ws.get_all_values()

    existing_file_ids = set()
    existing_name_lang = set()
    for row in existing_values[1:]:
        if len(row) >= 1 and row[0].strip():
            existing_file_ids.add(row[0].strip())
        if len(row) >= 3 and (row[1].strip() or row[2].strip()):
            existing_name_lang.add((row[1].strip(), row[2].strip()))

    query = f"'{folder_id}' in parents and trashed = false"
    all_files = []
    page_token = None

    while True:
        results = (
            drive_service.files()
            .list(
                q=query,
                fields="nextPageToken, files(id, name, size, mimeType)",
                pageSize=1000,
                pageToken=page_token,
            )
            .execute()
        )
        all_files.extend(results.get("files", []))
        page_token = results.get("nextPageToken")
        if not page_token:
            break

    new_rows_to_append = []
    new_movies_ordered = []
    seen_new_movies = set()

    for f in all_files:
        if f.get("mimeType") == "application/vnd.google-apps.folder":
            continue

        file_id = f.get("id", "").strip()
        raw_name = f.get("name", "")
        movie_name, language = parse_subtitle_filename(raw_name)
        file_size = format_size(f.get("size"))

        already_in_sheet = (
            file_id in existing_file_ids
            or (movie_name, language) in existing_name_lang
        )

        if not already_in_sheet:
            new_rows_to_append.append([file_id, movie_name, language, file_size])
            existing_file_ids.add(file_id)
            existing_name_lang.add((movie_name, language))

            if movie_name not in seen_new_movies:
                seen_new_movies.add(movie_name)
                new_movies_ordered.append(movie_name)

    if new_rows_to_append:
        start_row = len(existing_values) + 1
        if start_row < 2:
            start_row = 2
        end_row = start_row + len(new_rows_to_append) - 1
        ws.update(values=new_rows_to_append, range_name=f"A{start_row}:D{end_row}")

    for movie in new_movies_ordered:
        msg = f"🎬 New 1 Movie Added Google Sheet! 😊\n\n{movie}"
        send_telegram_message(bot_token, chat_id, msg)


if __name__ == "__main__":
    main()

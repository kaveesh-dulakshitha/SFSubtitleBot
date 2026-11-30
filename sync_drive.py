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


def clean_title_prefix(text):
    cleaned = re.sub(r"[\s\-–—._:|]+$", "", text)
    cleaned = re.sub(r"^[\s\-–—._:|]+", "", cleaned)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def parse_subtitle_filename(filename):
    """
    - TV Series (උදා: 'Dark S03E01 English Subtitle.srt' හෝ 'Dark.S03.Sinhala.srt'):
      -> name: 'Dark S03'
    - Movie (උදා: '#Cult (2026) English Subtitle.srt'):
      -> name: '#Cult (2026)'
    - language: 'English' හෝ 'Sinhala'
    """
    base_name = os.path.splitext(filename)[0]

    season_match = re.search(r"\b(S\d{1,2})(?:E\d{1,3})?\b", base_name, re.IGNORECASE)
    if season_match:
        series_part = clean_title_prefix(base_name[: season_match.start()].replace(".", " "))
        season_part = season_match.group(1).upper()
        title_name = f"{series_part} {season_part}".strip() if series_part else season_part
        remainder = base_name[season_match.end() :]
    else:
        year_match = re.search(r"^(.*?\(\d{4}\))", base_name)
        if year_match:
            title_name = clean_title_prefix(year_match.group(1))
            remainder = base_name[year_match.end() :]
        else:
            title_name = clean_title_prefix(base_name)
            remainder = ""

    lang_match = re.search(r"\b(Sinhala|English)\b", remainder, re.IGNORECASE)
    if lang_match:
        language = lang_match.group(1).capitalize()
    else:
        lang_fallback = re.search(r"\b(Sinhala|English)\b", base_name, re.IGNORECASE)
        language = lang_fallback.group(1).capitalize() if lang_fallback else "Unknown"

    return title_name, language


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

    drive_files_map = {}
    for f in all_files:
        if f.get("mimeType") == "application/vnd.google-apps.folder":
            continue
        fid = f.get("id", "").strip()
        if not fid:
            continue
        title_name, language = parse_subtitle_filename(f.get("name", ""))
        file_size = format_size(f.get("size"))
        drive_files_map[fid] = [fid, title_name, language, file_size]

    kept_rows = []
    seen_in_sheet = set()
    previous_sheet_titles = set()

    for row in existing_values[1:]: 
        if not row or not row[0].strip():
            continue
        old_fid = row[0].strip()
        if len(row) >= 2 and row[1].strip():
            previous_sheet_titles.add(row[1].strip())

        if old_fid in drive_files_map and old_fid not in seen_in_sheet:
            
            kept_rows.append(drive_files_map[old_fid])
            seen_in_sheet.add(old_fid)

    newly_added_rows = []
    unique_new_titles = []
    seen_new_titles = set()

    for fid, row_data in drive_files_map.items():
        if fid not in seen_in_sheet:
            newly_added_rows.append(row_data)
            seen_in_sheet.add(fid)

            title_name = row_data[1]
            if title_name not in previous_sheet_titles and title_name not in seen_new_titles:
                seen_new_titles.add(title_name)
                unique_new_titles.append(title_name)

    final_rows = kept_rows + newly_added_rows

    old_row_count = len(existing_values)
    new_row_count = len(final_rows) + 1

    if final_rows:
        ws.update(values=final_rows, range_name=f"A2:D{new_row_count}")

    if old_row_count > new_row_count:
        ws.batch_clear([f"A{new_row_count + 1}:D{old_row_count}"])

    batch_size = 20
    for i in range(0, len(unique_new_titles), batch_size):
        batch = unique_new_titles[i : i + batch_size]
        titles_list = "\n".join(batch)
        msg = f"🎬 New {len(batch)} Added Google Sheet! 😊\n\n{titles_list}"
        send_telegram_message(bot_token, chat_id, msg)


if __name__ == "__main__":
    main()

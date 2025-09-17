import gspread
from oauth2client.service_account import ServiceAccountCredentials
from datetime import datetime

# Название вашей таблицы в Google Sheets
SHEET_NAME = "Hickmet_visa_applicants"

# Файл с ключами от сервисного аккаунта
CREDENTIALS_FILE = "hickmet-sheets-69f4dfdb3fdd.json"  # ✅ замени на имя твоего файла

def get_sheet():
    scope = [
        "https://spreadsheets.google.com/feeds",
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive"
    ]
    creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    client = gspread.authorize(creds)
    sheet = client.open(SHEET_NAME).sheet1
    return sheet

def append_passport_data(person: dict):
    sheet = get_sheet()
    sheet.append_row([
        datetime.now().strftime("%d.%m.%Y %H:%M:%S"),
        person.get("Фамилия", ""),
        person.get("Имя", ""),
        person.get("ИИН", ""),
        person.get("Номер паспорта", ""),
        person.get("Дата рождения", ""),
        person.get("Пол", ""),
        person.get("Место рождения", ""),
        person.get("Дата выдачи", ""),
        person.get("Срок действия", ""),
    ])

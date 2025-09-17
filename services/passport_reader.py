from pdf2image import convert_from_path
import pytesseract
import re
import os
from PIL import Image, ImageEnhance, ImageFilter
from pathlib import Path
import cv2
import numpy as np
import os
import re
import random
import uuid
import easyocr

PASSPORT_CROP_COORDS = {
    "Фамилия": (1500, 862, 2200, 930),
    "Имя": (1500, 1045, 2200, 1110),
    "Номер паспорта": (2800, 430, 3500, 600),
    "ИИН": (2800, 1180, 3400, 1300),
    "Дата рождения": (1500, 1350, 2100, 1450),
    "Дата выдачи": (1500, 1550, 2100, 1650),
    "Срок действия": (1500, 1730, 2100, 1830),
    "Пол": (2530, 1170, 2630, 1300),
    "Гражданство": (1500, 1190, 2200, 1270),      # <-- добавьте реальные координаты!
    "Место рождения": (2530, 1350, 3000, 1450),  
}
ALT_FULLNAME_COORDS = (450, 2410, 3500, 2600)

 # примеры, уточни сам по своему шаблону

RUS_TO_ENG_LOCATION = {
    "КАЗАХСТАН": "KAZAKHSTAN",
    "КА3АХСТАН": "KAZAKHSTAN",
    "KA3AXCTAH": "KAZAKHSTAN",
    "KA3AKCTAH": "KAZAKHSTAN",
    "КАЗАКСТАН": "KAZAKHSTAN",
    "КА3АКСТАН": "KAZAKHSTAN",
    "РОССИЯ": "RUSSIA",
    "КИРГИЗИЯ": "KYRGYZSTAN",
    "КЫРГЫЗСТАН": "KYRGYZSTAN",
    "УЗБЕКИСТАН": "UZBEKISTAN",
    "Y3BEKMCTAH": "UZBEKISTAN",
    "Y3BEKИCTAH": "UZBEKISTAN",
    "У3BEKMCTAH": "UZBEKISTAN",
    "ТАДЖИКИСТАН": "TAJIKISTAN",
    "ТУРКМЕНИЯ": "TURKMENISTAN",
    "БЕЛАРУСЬ": "BELARUS",
    "АРМЕНИЯ": "ARMENIA",
    "АЗЕРБАЙДЖАН": "AZERBAIJAN",
    "ГРУЗИЯ": "GEORGIA",
    "КИТАЙ": "CHINA",
}

# Координаты для вырезки лица
FACE_CROP_COORDS = (300, 710, 1500, 2130)  # x, y, x+w, y+h
FACE_FINAL_SIZE = (300, 300)  # пикселей 

def preprocess_image(image: Image.Image) -> Image.Image:
    # В оттенки серого
    gray = image.convert('L')

    # Увеличим контраст
    contrast = ImageEnhance.Contrast(gray).enhance(2.5)

    # Немного чёткости
    sharpened = contrast.filter(ImageFilter.SHARPEN)

    return sharpened

def pdf_passport_to_face_image_fixed(pdf_path, output_path, max_size_kb=100, dpi=300, final_size=(300, 300)):
    """
    1. Конвертирует первую страницу PDF в изображение.
    2. Вырезает лицо по фиксированным координатам.
    3. Центрирует лицо на квадратном фоне.
    4. Сжимает до ≤ max_size_kb.
    5. Сохраняет результат в JPEG.
    """
    images = convert_from_path(pdf_path, dpi=dpi)
    if not images:
        raise Exception("❌ Не удалось конвертировать PDF в изображение.")

    img = images[0]

    # Вырезаем лицо по фиксированным координатам
    x1, y1, x2, y2 = FACE_CROP_COORDS
    face_img = img.crop((x1, y1, x2, y2))
    face_img = face_img.resize((FACE_FINAL_SIZE[0], FACE_FINAL_SIZE[1] - 40))  

    # Центрируем лицо на квадратном фоне
    face_img = face_img.resize((final_size[0], final_size[1] - 40))  # Немного меньше по высоте
    canvas = Image.new("RGB", final_size, (255, 255, 255))
    top_offset = (final_size[1] - face_img.size[1]) // 2
    canvas.paste(face_img, (0, top_offset))

    # Сжимаем изображение до нужного размера
    quality = 95
    while True:
        canvas.save(output_path, format="JPEG", quality=quality, dpi=(72, 72))
        if os.path.getsize(output_path) <= max_size_kb * 1024 or quality <= 10:
            break
        quality -= 5

    print(f"✅ Фото лица сохранено: {output_path} ({os.path.getsize(output_path) // 1024} КБ)")

def clean_name_field(val):
    return re.sub(r"[^A-Za-z\-]", "", val or "")


 
def translate_location_rus_to_eng(value: str) -> str:
    if not value:
        return value
    cleaned = value.strip().upper()
    return RUS_TO_ENG_LOCATION.get(cleaned, cleaned)

def build_passport_data(passport_path: str, index: int) -> dict:
    """
    Обрабатывает паспорт: извлекает данные по фиксированным координатам и сохраняет фото лица.
    Возвращает словарь с полями, готовыми для отправки в Selenium.
    """
    # Путь к фото лица
    face_photo_path = os.path.join("static", "temp_files", f"face_{index}.jpg")

    # 1. Вырезать лицо
    pdf_passport_to_face_image_fixed(passport_path, face_photo_path)

    # 2. Извлекаем данные по фиксированным координатам
    info = extract_passport_info_from_image(passport_path, index)

    # 3. Перевод гражданства и места рождения
    citizenship = translate_location_rus_to_eng(info.get("Гражданство", ""))
    birthplace = translate_location_rus_to_eng(info.get("Место рождения", ""))

    # 4. Финальный словарь данных паспорта
    passport_data = {
        "Имя": clean_name_field(info.get("Имя", "")),
        "Фамилия": clean_name_field(info.get("Фамилия", "")),
        "Гражданство": citizenship,
        "Пол": info.get("Пол", ""),
        "Номер паспорта": info.get("Номер паспорта", ""),
        "ИИН": info.get("ИИН", ""),
        "Место рождения": birthplace,
        "Дата рождения": info.get("Дата рождения", ""),
        "Дата выдачи": info.get("Дата выдачи", ""),
        "Срок действия": info.get("Срок действия", ""),
        "Фото": face_photo_path
    }

    return passport_data

import os

def extract_passport_info_from_image(pdf_path: str, index: int) -> dict:
    images = convert_from_path(pdf_path, dpi=300, first_page=1, last_page=1)
    if not images:
        raise Exception("❌ Не удалось конвертировать PDF")

    image = images[0]
    result = {}

    # Сначала распознаём все поля по координатам (но язык выбираем в extract_text_from_image)
    for field, coords in PASSPORT_CROP_COORDS.items():
        result[field] = extract_text_from_image(image, coords, field_name=field)

    # 👉 MRZ — ПРИОРИТЕТ: если удалось вытащить, ПЕРЕЗАТИРАЕМ имя/фамилию тем, что из MRZ
    mrz_names = fallback_extract_name_from_mrz(image)  # {'Имя': ..., 'Фамилия': ...} или {}
    if mrz_names.get("Имя"):
        result["Имя"] = mrz_names["Имя"]
    if mrz_names.get("Фамилия"):
        result["Фамилия"] = mrz_names["Фамилия"]

    return result




def extract_text_from_image(image: Image.Image, crop_coords, field_name=None) -> str:
    cropped_image = image.crop(crop_coords)

    # небольшой padding
    padding = 2
    new_width = cropped_image.width + padding * 2
    new_height = cropped_image.height + padding * 4

    padded_image = Image.new("RGB", (new_width, new_height), color="white")
    padded_image.paste(cropped_image, (padding, padding))

    preprocessed_image = preprocess_image(padded_image)

    # язык: для "Гражданство" и "Место рождения" — eng+rus, иначе — eng
    langs = "eng+rus" if field_name in ("Гражданство", "Место рождения") else "eng"

    text = pytesseract.image_to_string(preprocessed_image, lang=langs).strip()
    if not text:
        text = pytesseract.image_to_string(preprocessed_image, lang=langs, config="--psm 6").strip()

    return text


def parse_mrz_line(raw_text: str):
    """
    Парсит строку MRZ вида 'KARLLEN<<ZHANEL<<<<<<<<<<' в {'Фамилия': 'KARLLEN', 'Имя': 'ZHANEL'}
    """
    raw_text = raw_text.replace(' ', '').replace('\n', '').upper()

    # Делим по двойным угловым скобкам
    if '<<' not in raw_text:
        return {}

    surname_part, name_part = raw_text.split('<<', 1)

    # Очищаем от < и оставляем только буквы
    surname = surname_part.replace('<', '')
    name = name_part.split('<')[0]  # Только до первого < после имени

    return {
        "Фамилия": surname,
        "Имя": name
    }

def fallback_extract_name_from_mrz(image: Image.Image) -> dict:
    cropped = image.crop(ALT_FULLNAME_COORDS)


    preprocessed = preprocess_image(cropped)
    text = pytesseract.image_to_string(preprocessed, lang='eng', config='--psm 6')

    if not text.strip():
        return {}

    return parse_mrz_line(text)

# --- шаг 0: ч/б ---
def step0_black_white_only(img, t_black=120, t_white=200):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    bw = np.where(gray < t_black, 0, 255).astype(np.uint8)
    return bw

# --- шаг 1: closing ---
def step1_closing(bw, ksize=3, iters=1):
    inv = cv2.bitwise_not(bw)  # цифры -> белые
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (ksize, ksize))
    closed = cv2.morphologyEx(inv, cv2.MORPH_CLOSE, kernel, iterations=iters)
    out = cv2.bitwise_not(closed)  # обратно: чёрные цифры на белом
    return out

# --- шаг 2: удаление мелкого мусора ---
def step2_remove_small(bw, min_area=5):
    inv = cv2.bitwise_not(bw)
    contours, _ = cv2.findContours(inv, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    mask = np.zeros_like(inv)
    for cnt in contours:
        if cv2.contourArea(cnt) >= min_area:
            cv2.drawContours(mask, [cnt], -1, 255, thickness=1)
    out = np.where(mask == 255, bw, 255).astype(np.uint8)
    return out

# --- OCR reader (инициализируем один раз) ---
reader = easyocr.Reader(['en'], gpu=False)

def _ocr_digits(image_path: str) -> str:
    results = reader.readtext(
        image_path,
        detail=1,
        paragraph=False
    )
    digits = ""
    for _, text, conf in results:
        digits += re.sub(r"[^0-9]", "", text)
    return digits

def extract_code(image_path: str, temp_dir: str, debug: bool = False) -> str:
    """
    Полный пайплайн c двумя вариантами и опциональным сохранением шагов:
      - сохраняет промежуточные файлы в temp_dir (уникальные имена)
      - вариант A: closing ksize=3
      - вариант B: closing ksize=1
      - выбор: если длина ровно 5 у одного — вернуть его; если у обоих 5 — взять вариант A;
               иначе вернуть случайный из двух
      - если debug=False, все созданные файлы удаляются в конце
    """
    if not os.path.exists(temp_dir):
        os.makedirs(temp_dir, exist_ok=True)

    # список созданных файлов для последующего удаления
    created_files = []
    uid = uuid.uuid4().hex  # чтобы имена не конфликтовали при множественных вызовах

    # читаем исходник
    img = cv2.imdecode(np.fromfile(image_path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Не удалось открыть файл: {image_path}")

    # шаг 0: bw
    bw = step0_black_white_only(img, t_black=120, t_white=200)
    path_bw = os.path.join(temp_dir, f"{uid}_bw.png")
    cv2.imwrite(path_bw, bw); created_files.append(path_bw)

    # --- Вариант A (ksize=3) ---
    closed_k3 = step1_closing(bw, ksize=3, iters=1)
    path_closed_k3 = os.path.join(temp_dir, f"{uid}_closed_k3.png")
    cv2.imwrite(path_closed_k3, closed_k3); created_files.append(path_closed_k3)

    clean_k3 = step2_remove_small(closed_k3, min_area=5)
    path_clean_k3 = os.path.join(temp_dir, f"{uid}_clean_k3.png")
    cv2.imwrite(path_clean_k3, clean_k3); created_files.append(path_clean_k3)
    res_a = _ocr_digits(path_clean_k3)

    # --- Вариант B (ksize=1) ---
    closed_k1 = step1_closing(bw, ksize=1, iters=1)
    path_closed_k1 = os.path.join(temp_dir, f"{uid}_closed_k1.png")
    cv2.imwrite(path_closed_k1, closed_k1); created_files.append(path_closed_k1)

    clean_k1 = step2_remove_small(closed_k1, min_area=5)
    path_clean_k1 = os.path.join(temp_dir, f"{uid}_clean_k1.png")
    cv2.imwrite(path_clean_k1, clean_k1); created_files.append(path_clean_k1)
    res_b = _ocr_digits(path_clean_k1)

    # --- выбор результата по твоим правилам ---
    len_a, len_b = len(res_a), len(res_b)
    if len_a == 5 and len_b != 5:
        final = res_a
    elif len_b == 5 and len_a != 5:
        final = res_b
    elif len_a == 5 and len_b == 5:
        final = res_a  # приоритет вариант A (ksize=3)
    else:
        final = random.choice([res_a, res_b])

    # --- удаление временных файлов, если не debug ---
    if not debug:
        for f in created_files:
            try:
                os.remove(f)
            except OSError:
                pass

    return final





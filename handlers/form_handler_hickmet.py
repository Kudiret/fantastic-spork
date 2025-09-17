import logging
import asyncio
import os
from pathlib import Path
from datetime import datetime
from aiogram import types
from aiogram.dispatcher import FSMContext, Dispatcher
from aiogram.types import InputFile
from aiogram.dispatcher.filters.state import State, StatesGroup
from selenium.webdriver.chrome.options import Options
import tempfile
import shutil
from selenium import webdriver
import re
import time
from services import visa_submitter as vs
import imaplib
import email
import asyncio
import time
import os
import re
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from services.passport_reader import extract_code
from aiogram.dispatcher import FSMContext
from aiogram import types
from aiogram.dispatcher.filters.state import State, StatesGroup
import os
import time
import shutil
from aiogram.types import InputFile  # если ещё не импортировано
from pathlib import Path
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
from PIL import Image

# === Глобальный DRIVER_POOL ===
# Теперь хранит chat_id для отправки сообщений

_driver = None
# --- Настройка логгера ---
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    handlers=[
        logging.FileHandler("bot_errors.log", encoding="utf-8"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger("visa-bot")

# --- Импорты сервисов с try/except ---
try:
    from services.passport_reader import build_passport_data,PASSPORT_CROP_COORDS,convert_from_path,preprocess_image
except ImportError as e:
    logger.error(f"Ошибка импорта passport_reader: {e}")
    build_passport_data = None

try:
    from services.visa_submitter import (
        start_login_and_get_captcha,
        finish_login_with_captcha,
        click_send_otp_button,
        verify_email_otp,
        set_telegram_bot,
        submit_all_groups,
        log_step_async
    )
except ImportError as e:
    logger.error(f"Ошибка импорта visa_submitter_group: {e}")
    start_login_and_get_captcha = finish_login_with_captcha = click_send_otp_button = verify_email_otp = set_telegram_bot = submit_all_groups = None

TEMP_DIR = "static/temp_files"
MAX_TOTAL_PASSPORTS = 50

class VisaGroupForm(StatesGroup):
    collecting_passports = State()
    waiting_for_group_name = State()
    correcting_action = State()        # ждём выбор: исправить/пропустить
    correcting_name = State()          # ждём ввод нового Имени
    correcting_surname = State() 

# --- /start ---
async def start_form(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    
    # Проверка 1: FSM состояние (для этапов загрузки паспортов/коррекции)
    current_state = await state.get_state()
    if current_state is not None:
        await message.answer("⚠️ У вас уже есть активная заявка. Завершите её или используйте /cancel")
        return
    
    # Проверка 2: Активная сессия драйвера (для этапа обработки капчи/подачи)
    if user_id in user_sessions and user_sessions[user_id].get('in_progress'):
        await message.answer("⚠️ У вас уже запущен процесс подачи заявки. Дождитесь его завершения.")
        return
    
    # Если все проверки пройдены - начинаем новый процесс
    await state.update_data(passport_data_list=[])
    await message.answer(
        "📄 Отправьте PDF-файлы паспортов (до 50, по 10 файлов за сообщение).\n"
        "Когда все паспорта будут отправлены, напишите любой текст (например, 'готово')."
    )
    await VisaGroupForm.collecting_passports.set()

# --- Загрузка и учёт PDF-файлов ---
async def handle_pdf_file(message: types.Message, state: FSMContext):
    if not message.document:
        await message.answer("⚠️ Пожалуйста, отправьте файл в формате PDF.")
        return

    # Сохраняем PDF-файл
    file = await message.document.download(destination_dir=TEMP_DIR)
    passport_data = {
        "file_path": file.name,
        "file_name": message.document.file_name,
        "message_id": message.message_id
    }

    # Обновляем список в состоянии
    data = await state.get_data()
    passport_data_list = data.get("passport_data_list", [])
    passport_data_list.append(passport_data)
    await state.update_data(passport_data_list=passport_data_list)

    total_files = len(passport_data_list)
    await message.answer(
        f"📄 Получен файл: {passport_data['file_name']}\n"
        f"Всего файлов: {total_files}."
    )

    # Ставим состояние сбора паспортов, чтобы текст следом считался как имя группы
    await VisaGroupForm.collecting_passports.set()




def correction_keyboard(need_name: bool, need_surname: bool) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    if need_name:
        kb.add(KeyboardButton("✏️ Исправить имя"))
    if need_surname:
        kb.add(KeyboardButton("✏️ Исправить фамилию"))
    kb.add(KeyboardButton("⏭ Пропустить паспорт"))
    return kb


async def start_next_correction(message: types.Message, state: FSMContext):
    data = await state.get_data()
    pending = data.get("pending_corrections", [])
    cursor = data.get("correction_cursor", 0)

    if cursor >= len(pending):
        # правки закончились — формируем итоговый список и продолжаем
        final_list = data.get("parsed_passports", [])
        await state.update_data(passport_data_list=final_list)
        await message.answer(
            f"✅ Исправления завершены. Итого к отправке: {len(final_list)}.", 
            reply_markup=ReplyKeyboardRemove()
        )
        return await ask_for_captcha(message, state)

    item = pending[cursor]
    person = item["person"]
    need_name = item["need_name"]
    need_surname = item["need_surname"]

    text = (
        "⚠️ Требуется исправление данных паспорта.\n"
        f"Номер: {person.get('Номер паспорта','—')}\n"
        f"Имя: {person.get('Имя','—')}  ({'неверно' if need_name else 'ок'})\n"
        f"Фамилия: {person.get('Фамилия','—')}  ({'неверно' if need_surname else 'ок'})\n\n"
        "Выберите действие:"
    )
    await message.answer(text, reply_markup=correction_keyboard(need_name, need_surname))
    await VisaGroupForm.correcting_action.set()


# --- Завершение сбора паспортов и их разбор ---
async def handle_finish_passport_collecting(message: types.Message, state: FSMContext):
    data = await state.get_data()
    passport_files = data.get("passport_data_list", [])

    if not passport_files:
        await message.answer("⚠️ Вы не отправили ни одного паспорта.")
        return

    # Сохраняем имя группы из текста сообщения
    group_name = message.text.strip()
    if not group_name:
        await message.answer("⚠️ Пожалуйста, введите корректное имя группы.")
        return

    # Сортировка паспортов по порядку
    #passport_files.sort(key=lambda x: x["message_id"])
    passport_files.sort(key=lambda x: x.get("message_id", 0))


    # Обновляем состояние
    await state.update_data(
        group_name=group_name,
        original_files=passport_files,
        current_index=0,
        parsed_passports=[],
    )

    await message.answer(f"✅ Имя группы сохранено: *{group_name}*\n\nНачинаю обработку паспортов...", parse_mode="Markdown")
    return await process_next_passport(message, state)





def save_debug_crops_for_field(pdf_path: str, field: str, index: int):
    """
    Вырезает из первой страницы PDF область для указанного поля (Имя/Фамилия),
    сохраняет RAW-кроп и кроп после preprocess_image с padding.
    Возвращает tuple: (raw_path, preprocessed_path).
    """
    if field not in PASSPORT_CROP_COORDS:
        raise ValueError(f"Нет координат для поля: {field}")

    os.makedirs("static/temp_files", exist_ok=True)
    images = convert_from_path(pdf_path, dpi=300, first_page=1, last_page=1)
    if not images:
        raise Exception("❌ Не удалось конвертировать PDF")

    page_img = images[0]
    crop_box = PASSPORT_CROP_COORDS[field]

    # RAW кроп
    raw_img = page_img.crop(crop_box)
    raw_path = os.path.join("static", "temp_files", f"debug_{index}_{field}_raw.png")
    raw_img.save(raw_path)

    # Добавляем padding для debug и OCR
    padding = 2
    new_width = raw_img.width + padding * 2
    new_height = raw_img.height + padding * 2
    padded_img = Image.new("RGB", (new_width, new_height), color="white")
    padded_img.paste(raw_img, (padding, padding))

    # Preprocessed кроп (с padding)
    pre_img = preprocess_image(padded_img)
    pre_path = os.path.join("static", "temp_files", f"debug_{index}_{field}_pre.png")
    pre_img.save(pre_path)

    return raw_path, pre_path

async def process_next_passport(message: types.Message, state: FSMContext):
    set_telegram_bot(message.bot, message.chat.id)
    data = await state.get_data()
    files = data.get("original_files", [])
    i = data.get("current_index", 0)
    parsed = data.get("parsed_passports", [])

    # если дошли до конца — фиксируем итог и двигаемся дальше по вашему сценарию
    if i >= len(files):
        await state.update_data(passport_data_list=parsed)
        await message.answer(f"🏁 Обработка завершена. Готово к отправке: {len(parsed)}.")
        return await ask_for_captcha(message, state)

    file_item = files[i]
    file_path = file_item["file_path"]

    await log_step_async(f"🔧 Обрабатываю паспорт {i+1}/{len(files)}…",state)

    try:
        # распознаём
        if not build_passport_data:
            raise Exception("Не удалось загрузить сервис распознавания паспортов.")
        person = build_passport_data(file_path, i)

        # валидации
        bad_expire = not IsValidPassportByExpire(person["Срок действия"])
        need_name = not is_valid_name(person["Имя"])
        need_surname = not is_valid_name(person["Фамилия"])

        if bad_expire:
            await message.answer(
                f"❌ Паспорт {person.get('Номер паспорта','—')} отклонён: срок действия менее 6 месяцев."
            )
            # переходим к следующему
            await state.update_data(current_index=i+1)
            return await process_next_passport(message, state)

        if need_name or need_surname:
            # кроп зоны имени/фамилии для дебага
            try:
                if need_name:
                    raw, pre = save_debug_crops_for_field(file_path, "Имя", i)
                    #await message.answer_photo(InputFile(raw), caption="🔍 Зона «Имя» (RAW)")
                    await message.answer_photo(InputFile(pre), caption="🔍 Зона «Имя» (после обработки)")
                if need_surname:
                    raw, pre = save_debug_crops_for_field(file_path, "Фамилия", i)
                    #await message.answer_photo(InputFile(raw), caption="🔍 Зона «Фамилия» (RAW)")
                    await message.answer_photo(InputFile(pre), caption="🔍 Зона «Фамилия» (после обработки)")
            except Exception as dbg_err:
                logger.warning(f"Не удалось отправить кропы: {dbg_err}")

            # ставим на паузу и просим пользователя исправить прямо сейчас
            await state.update_data(
                current_index=i,               # остаёмся на этом индексе
                current_person=person,
                need_name=need_name,
                need_surname=need_surname,
            )

            txt = (
                "⚠️ Требуется исправление данных.\n"
                f"Номер: {person.get('Номер паспорта','—')}\n"
                f"Имя: {person.get('Имя','—')}  ({'неверно' if need_name else 'ок'})\n"
                f"Фамилия: {person.get('Фамилия','—')}  ({'неверно' if need_surname else 'ок'})\n\n"
                "Выберите действие:"
            )
            await message.answer(txt, reply_markup=correction_keyboard(need_name, need_surname))
            return await VisaGroupForm.correcting_action.set()


        # если всё ок — добавляем и идём дальше
        parsed.append(person)
        await state.update_data(parsed_passports=parsed, current_index=i+1)
        await log_step_async(f"✅ Паспорт {i+1} принят.",state)
        return await process_next_passport(message, state)

    except Exception as e:
        logger.error(f"Ошибка разбора паспорта {file_path}: {e}")
        await log_step_async(f"❌ Ошибка при обработке файла №{i+1}: {e}",state)
        # просто пропускаем этот файл и идём дальше
        await state.update_data(current_index=i+1)
        return await process_next_passport(message, state)

    finally:
        try:
            os.remove(file_path)
        except Exception as del_err:
            logger.warning(f"Не удалось удалить {file_path}: {del_err}")

#fdvsasdfa
async def handle_correction_action(message: types.Message, state: FSMContext):
    choice = message.text.strip()
    data = await state.get_data()

    need_name = data.get("need_name", False)
    need_surname = data.get("need_surname", False)

    if choice == "⏭ Пропустить паспорт":
        # просто сдвигаем индекс и продолжаем
        i = data.get("current_index", 0)
        await state.update_data(current_index=i+1)
        await message.answer("⏭ Паспорт пропущен.", reply_markup=ReplyKeyboardRemove())
        return await process_next_passport(message, state)

    if choice == "✏️ Исправить имя" and need_name:
        await message.answer("Введите корректное имя (латиница, ≤15):", reply_markup=ReplyKeyboardRemove())
        return await VisaGroupForm.correcting_name.set()

    if choice == "✏️ Исправить фамилию" and need_surname:
        await message.answer("Введите корректную фамилию (латиница, ≤15):", reply_markup=ReplyKeyboardRemove())
        return await VisaGroupForm.correcting_surname.set()

    await message.answer("Пожалуйста, выберите один из вариантов на клавиатуре.")


async def handle_corrected_name(message: types.Message, state: FSMContext):
    new_name = message.text.strip()
    if not is_valid_name(new_name):
        return await message.answer("❌ Неверный формат. Только латиница, ≤15. Попробуйте ещё раз.")

    data = await state.get_data()
    person = data.get("current_person", {})
    person["Имя"] = new_name

    # обновляем флаг
    need_surname = data.get("need_surname", False)
    await state.update_data(current_person=person, need_name=False)

    if need_surname:
        await message.answer("Теперь введите корректную фамилию (латиница, ≤15):")
        return await VisaGroupForm.correcting_surname.set()

    # если фамилия не требовалась — принимаем паспорт и идём дальше
    i = data.get("current_index", 0)
    parsed = data.get("parsed_passports", [])
    parsed.append(person)
    await state.update_data(parsed_passports=parsed, current_index=i+1)
    await log_step_async("✅ Паспорт обновлён и добавлен.",state)
    return await process_next_passport(message, state)


async def handle_corrected_surname(message: types.Message, state: FSMContext):
    new_surname = message.text.strip()
    if not is_valid_name(new_surname):
        return await log_step_async("❌ Неверный формат. Только латиница, ≤15. Попробуйте ещё раз.",state)

    data = await state.get_data()
    person = data.get("current_person", {})
    person["Фамилия"] = new_surname

    # обновляем флаг
    need_name = data.get("need_name", False)
    await state.update_data(current_person=person, need_surname=False)

    if need_name:
        await message.answer("Теперь введите корректное имя (латиница, ≤15):")
        return await VisaGroupForm.correcting_name.set()

    # если имя не требовалось — принимаем паспорт и дальше
    i = data.get("current_index", 0)
    parsed = data.get("parsed_passports", [])
    parsed.append(person)
    await state.update_data(parsed_passports=parsed, current_index=i+1)
    await message.answer("✅ Паспорт обновлён и добавлен.")
    return await process_next_passport(message, state)

def create_chrome_driver():
    options = Options()
    options.add_argument("--headless=new")  # современный headless
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-infobars")
    options.add_argument("--disable-extensions")
    options.add_argument("--disable-software-rasterizer")
    options.add_argument("--disable-background-networking")
    options.add_argument("--disable-background-timer-throttling")
    options.add_argument("--disable-renderer-backgrounding")
    options.add_argument("--window-size=1200,900")
    options.add_argument("--disable-features=site-per-process")
    options.add_argument("--force-device-scale-factor=1")
    options.add_argument("--no-first-run")
    options.add_argument("--mute-audio")
    options.add_argument("--disable-blink-features=AutomationControlled")

    # Важно: Увеличить SHM размер в Docker (если используешь)
    os.environ['TMPDIR'] = '/tmp'  # или '/dev/shm' если есть

    return webdriver.Chrome(options=options)
CAPTCHA_REFRESH_XPATH = "//img[@alt='Refresh' or contains(@src,'Refresh.png')]"

# В начале файла добавить:
user_sessions = {}  # {user_id: {'driver': driver, 'in_progress': bool, 'start_time': timestamp}}

async def ask_for_captcha(message, state):
    user_id = message.from_user.id
    
    # Проверяем, есть ли уже активная сессия
    if user_id in user_sessions and user_sessions[user_id].get('in_progress'):
        await message.answer("⚠️ У вас уже есть активная заявка. Дождитесь её завершения.")
        return
    
    # Создаем новую сессию
    driver = create_chrome_driver()
    user_sessions[user_id] = {
        'driver': driver,
        'in_progress': True,
        'start_time': time.time()
    }
    
    # НЕ используем глобальный _driver!
    vs.set_driver(driver)

    if not vs.start_login_and_get_captcha:
        await message.answer("❌ Не удалось загрузить сервис входа на сайт визы.")
        # Очищаем сессию при ошибке
        await cleanup_user_session(user_id)
        return

    try:
        # ВНЕШНИЙ ЦИКЛ: максимум 10 перезапусков браузера
        for _restart in range(10):
            set_telegram_bot(message.bot, message.chat.id)
            await log_step_async("🔄 В прогрессе...", state)
            
            # ВНУТРИ ОДНОЙ СЕССИИ: максимум 3 отправки капчи
            for i in range(3):
                await log_step_async(f'Попытка {i+1}', state)
                
                # Используем драйвер из сессии пользователя
                driver = user_sessions[user_id]['driver']
                
                # 1) получить текущую капчу
                captcha_path = await vs.start_login_and_get_captcha(
                    email="vhickmet@gmail.com",
                    password="Hickmet-2008",
                    temp_dir=TEMP_DIR
                )

                # 2) крутить рефреш до тех пор, пока не станет длина 5
                code = ""
                for _refresh_guard in range(200):
                    code = await asyncio.to_thread(extract_code, captcha_path, TEMP_DIR, False)
                    if len(code) == 5:
                        break

                    # refresh капчи
                    try:
                        btn = WebDriverWait(driver, 10).until(
                            EC.element_to_be_clickable((By.XPATH, CAPTCHA_REFRESH_XPATH))
                        )
                        btn.click()
                        await asyncio.sleep(1.2)
                        captcha_path = await vs.start_login_and_get_captcha(
                            email="vhickmet@gmail.com",
                            password="Hickmet-2008",
                            temp_dir=TEMP_DIR
                        )
                    except Exception as e:
                        logger.warning(f"Не удалось обновить капчу: {e}")
                        await asyncio.sleep(1.0)
                        continue

                # 3) отправляем капчу
                await vs.finish_login_with_captcha(code)
                await asyncio.sleep(2.0)

                # 4) проверка успеха
                if "OTPAuth" in driver.current_url:
                    # уже на странице OTP — отправляем запрос на отправку кода
                    try:
                        await vs.click_send_otp_button(message=message, state=state)
                    except Exception as e:
                        await message.answer(f"Кнопка отправки OTP: {e}")

                    # --- ЛОГИКА из handle_captcha: авто-получение OTP и продолжение процесса ---
                    try:
                        await log_step_async("📩 Ожидаю код подтверждения на почте...", state)

                        # 🟢 Получаем OTP автоматически
                        otp = get_last_otp()
                        if not otp:
                            await message.answer("❌ Не удалось получить OTP-код с почты.")
                            await state.finish()
                            return

                        await log_step_async(f"✅ Получен OTP: {otp}\n⏳ Продолжаю подачу заявок...", state)

                        await vs.verify_email_otp(otp, message=message, state=state)
                        set_telegram_bot(message.bot, message.chat.id)

                        data = await state.get_data()
                        
                        await submit_all_groups(
                            passport_data_list=data["passport_data_list"],
                            message=message,
                            email="vhickmet@gmail.com",
                            password="Hickmet-2008",
                            captcha=code,   # последний успешно введённый 5-значный код капчи
                            otp=otp,
                            state=state
                        )
                    except Exception as e:
                        logger.error(f"Ошибка во время авторизации и подачи: {e}")
                        await log_step_async(f"❌ Ошибка: {e}", state)
                    finally:
                        await delete_status_messages(message, state)
                        await state.finish()

                    return  # УСПЕХ — весь сценарий завершён

            # Если три раза не удалось в текущей сессии → закрыть и попробовать заново
            try:
                driver.quit()
            except Exception:
                pass

            # Создаем новый драйвер и обновляем сессию
            driver = create_chrome_driver()
            user_sessions[user_id]['driver'] = driver  # ← ВАЖНО: обновляем в сессии!
            vs.set_driver(driver)

        # Если после 10 полных перезапусков не вышло
        await message.answer("❌ Не удалось пройти капчу после 10 попыток.")
        await state.finish()

    except Exception as e:
        logger.error(f"Текст ошибки: {e}")
        await message.answer("❌ Ошибка при автоматической обработке капчи.")
        await state.finish()
    finally:
        # Обязательно очищаем сессию
        await cleanup_user_session(user_id)

# Вспомогательная функция для очистки сессии
async def cleanup_user_session(user_id):
    if user_id in user_sessions:
        try:
            user_sessions[user_id]['driver'].quit()
        except:
            pass
        del user_sessions[user_id]


async def delete_status_messages(message: types.Message, state: FSMContext):
    data = await state.get_data()
    ids = data.get("status_message_ids", [])
    # Удаляем дубликаты и пустые значения
    ids = list(set(int(mid) for mid in ids if str(mid).isdigit()))
    for msg_id in ids:
        try:
            await message.bot.delete_message(chat_id=message.chat.id, message_id=msg_id)
            await asyncio.sleep(0.4)  # небольшая задержка для Telegram API
        except Exception as e:
            logger.warning(f"Не удалось удалить сообщение {msg_id}: {e}")
    await state.update_data(status_message_ids=[])
# --- Валидация паспорта по сроку действия ---
def IsValidPassportByExpire(expiry_date: str) -> bool:
    try:
        expiry_dt = datetime.strptime(expiry_date, "%d.%m.%Y")
        today = datetime.today()
        delta = expiry_dt - today
        return delta.days >= 180
    except Exception as e:
        logger.warning(f"Ошибка при проверке срока действия паспорта: {e}")
        return False

def is_valid_name(name: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z]{1,15}", name))

import imaplib
import email
import re
import time

def get_last_otp(
    EMAIL="vhickmet@gmail.com", 
    PASSWORD="ounz ctew dqxl ukzh",
    IMAP_SERVER="imap.gmail.com", 
    IMAP_PORT=993,
    wait_time=180, 
    sender_filter="noreply@visitsaudi.com",
    subject_filter="Verification code to access your account"
):
    end_time = time.time() + wait_time
    otp_code = None

    while time.time() < end_time and not otp_code:
        try:
            # Подключение к почте
            mail = imaplib.IMAP4_SSL(IMAP_SERVER, IMAP_PORT)
            mail.login(EMAIL, PASSWORD)
            mail.select("inbox")

            # Ищем непрочитанные письма
            status, messages = mail.search(None, '(UNSEEN HEADER From "noreply@visitsaudi.com" HEADER Subject "Verification code to access your account")')
            if status == "OK":
                for num in messages[0].split():
                    _, data = mail.fetch(num, "(RFC822)")
                    raw_email = data[0][1]
                    msg = email.message_from_bytes(raw_email)

                    sender = msg["From"]
                    subject = msg["Subject"]

                    if sender_filter in sender and subject_filter in subject:
                        # Извлекаем тело
                        body = msg.get_payload(decode=True)
                        if body:
                            body = body.decode()
                            found = re.search(r'font-weight:\s*bold[^>]*>(\d{5})</td>', body)
                            if found:
                                otp_code = found[1]
                                mail.logout()
                                return otp_code
        except Exception as e:
            print(f"[!] Ошибка при чтении почты: {e}")

        try:
            mail.logout()
        except:
            pass

        time.sleep(10)  # ожидание перед следующей проверкой

    return None


async def cleanup_stale_sessions():
    while True:
        try:
            current_time = time.time()
            stale_sessions = []
            
            for user_id, session in user_sessions.items():
                # Если сессия старше 30 минут - считаем зависшей
                session_age = current_time - session.get('start_time', current_time)
                if session_age > 1800:  # 30 минут = 1800 секунд
                    stale_sessions.append(user_id)
            
            # Очищаем зависшие сессии
            for user_id in stale_sessions:
                try:
                    user_sessions[user_id]['driver'].quit()
                    del user_sessions[user_id]
                    logger.info(f"🧹 Очищена зависшая сессия пользователя {user_id}")
                except Exception as e:
                    logger.warning(f"Ошибка при очистке сессии {user_id}: {e}")
            
            # Проверяем каждые 10 минут
            await asyncio.sleep(600)
            
        except Exception as e:
            logger.error(f"Ошибка в cleanup_stale_sessions: {e}")
            await asyncio.sleep(600)
            
async def cancel_process(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    
    # Очищаем FSM состояние
    await state.finish()
    
    # Очищаем сессию драйвера (используем готовую функцию)
    await cleanup_user_session(user_id)
    
    await message.answer("✅ Процесс отменен. Вы можете начать заново с /start")


# --- Регистрация хендлеров ---
def register_handlers(dp: Dispatcher):
    dp.register_message_handler(start_form, commands="start", state="*")
    dp.register_message_handler(cancel_process, commands="cancel", state="*")
    # Пользователь отправляет паспорта
    dp.register_message_handler(
        handle_pdf_file,
        content_types=types.ContentType.DOCUMENT,
        state=VisaGroupForm.collecting_passports
    )

    # После паспортов — текстовое сообщение = имя группы
    dp.register_message_handler(
        handle_finish_passport_collecting,  # 👈 именно сюда попадает имя группы!
        content_types=types.ContentType.TEXT,
        state=VisaGroupForm.collecting_passports
    )

    # --- Эти ниже остаются ---
    dp.register_message_handler(handle_correction_action, state=VisaGroupForm.correcting_action)
    dp.register_message_handler(handle_corrected_name, state=VisaGroupForm.correcting_name)
    dp.register_message_handler(handle_corrected_surname, state=VisaGroupForm.correcting_surname)



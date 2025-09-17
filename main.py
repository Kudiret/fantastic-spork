from aiogram import Bot, Dispatcher
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.utils import executor
from handlers import form_handler_hickmet
from config import BOT_TOKEN
import logging
import asyncio
import warnings
warnings.filterwarnings("ignore")

# Настройка логирования (полезно для отладки)
logging.basicConfig(level=logging.INFO)

# Создание бота и диспетчера
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(bot, storage=MemoryStorage())

# Регистрация хендлеров
form_handler_hickmet.register_handlers(dp)

async def start_background_tasks():
    """Запускаем фоновые задачи"""
    # Запускаем очистку зависших сессий в фоне
    asyncio.create_task(form_handler_hickmet.cleanup_stale_sessions())
    logging.info("🧹 Фоновая очистка сессий запущена")

if __name__ == "__main__":
    print("🚀 Бот запущен.")
    
    # Запускаем фоновые задачи
    loop = asyncio.get_event_loop()
    loop.run_until_complete(start_background_tasks())
    
    # Стартуем бота
    executor.start_polling(dp, skip_updates=True)
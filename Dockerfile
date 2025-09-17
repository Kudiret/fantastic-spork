FROM python:3.11

# Обновляем систему и устанавливаем зависимости
RUN apt-get update && apt-get install -y \
    build-essential \
    tesseract-ocr \
    poppler-utils \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    libgl1 \
    wget \
    unzip \
    curl \
    chromium-driver \
    chromium \
    libjpeg-dev zlib1g-dev libpng-dev libtiff-dev libopenjp2-7 \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# Устанавливаем переменные среды
ENV DISPLAY=:99
ENV PYTHONUNBUFFERED=1

# Рабочая директория
WORKDIR /app

# Устанавливаем torch (easyocr требует)
RUN pip install --no-cache-dir torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cpu

# Копируем requirements и устанавливаем Python-зависимости
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копируем всё приложение
COPY . .

# Создаем временную директорию
RUN mkdir -p static/temp_files

# Запускаем бота
CMD ["python", "main.py"]
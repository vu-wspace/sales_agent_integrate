FROM python:3.14-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY auth_service auth_service
COPY cart_service cart_service
COPY main.py database.py catalog.py promotions.py mailer.py ./

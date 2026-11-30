FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# CPU-only torch: the CUDA build is several GB and the embedding model runs fine on CPU
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
# The code imports itself as `phone_sales` and config.py finds data at parents[2] / 'data_schema' = /app/data_schema
COPY . src/phone_sales/
ENV PYTHONPATH=/app/src
CMD ["uvicorn", "phone_sales.api:app", "--host", "0.0.0.0", "--port", "8002"]

FROM python:3.12.12-slim-bookworm AS dependencies
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY services/ml-python/requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-torch.txt \
    && pip install --no-cache-dir -r requirements.txt

FROM dependencies AS checked
COPY services/ml-python/app.py services/ml-python/test_app.py ./
RUN pip install --no-cache-dir -r requirements-test.txt \
    && python -m unittest -v test_app

FROM dependencies AS runtime
COPY --from=checked /app/app.py ./
USER 10001:10001
EXPOSE 8080
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]

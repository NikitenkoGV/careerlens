FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --system --uid 10001 careerlens
COPY data/vacancies.sample.csv ./data/
USER 10001
CMD ["uvicorn", "careerlens.api:app", "--host", "0.0.0.0", "--port", "8000"]

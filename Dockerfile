# TAED demo image, for hosting on a lab server or any container host.
#   docker build -t taed-demo . && docker run -p 8000:8000 taed-demo
FROM python:3.12-slim
WORKDIR /app
COPY requirements-demo.txt .
RUN pip install --no-cache-dir -r requirements-demo.txt
COPY src/ src/
COPY templates/ templates/
COPY models/random_forest_pipeline.joblib models/
ENV PORT=8000
EXPOSE 8000
USER nobody
CMD gunicorn --chdir src backend:app --bind 0.0.0.0:$PORT --workers 1 --timeout 120

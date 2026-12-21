FROM python:3.12-slim
RUN pip install --no-cache-dir "onnxruntime==1.32.0" "tokenizers<1" numpy
WORKDIR /bench
COPY models ./models
COPY measure.py abstracts.json ./
ENTRYPOINT ["python", "measure.py"]

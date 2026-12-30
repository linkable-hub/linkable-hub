# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
FROM python:3.13-alpine
WORKDIR /app
COPY requirements.txt config.yaml ./
RUN pip install --no-cache-dir --only-binary :all: -r requirements.txt
COPY lampui ./lampui
COPY web ./web
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
CMD ["python3", "-m", "lampui"]

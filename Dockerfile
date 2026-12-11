FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV ACCEPT_EULA=Y
# La imagen instala msodbcsql18; el valor por defecto de la app es el driver 17.
ENV SQL_DRIVER="ODBC Driver 18 for SQL Server"

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl \
        gnupg \
        apt-transport-https \
        ca-certificates \
        unixodbc \
        unixodbc-dev \
        gcc \
        g++ \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
        | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
        > /etc/apt/sources.list.d/mssql-release.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt

RUN pip install --no-cache-dir -r /app/requirements.txt

# El contenedor corre en UTC; el resumen diario usa zoneinfo America/Bogota (paquete tzdata de requirements.txt).
# Si la zona no carga, la imagen no se construye.
RUN python -c "from zoneinfo import ZoneInfo; from datetime import datetime, timezone; print('tz ok', datetime.now(timezone.utc).astimezone(ZoneInfo('America/Bogota')).isoformat())"

COPY backend /app/backend

WORKDIR /app/backend

EXPOSE 5000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "5000"]
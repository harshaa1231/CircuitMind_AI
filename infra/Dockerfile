# DEPLOY.md fallback 1: the BUILD SERVICE ONLY on Render's free web service (or any container host). Same code, same
# toolchain archive (sha256-checked at startup), same policy + signature. Holds only BUILD_SIG_KEY.
FROM python:3.12-slim
RUN useradd --create-home --uid 10001 builder
WORKDIR /srv
COPY services/build/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/build/app.py services/build/toolchain.py ./
COPY services/build/cm ./cm
COPY toolchain/avr-min.tar.xz toolchain/avr-min.tar.xz.sha256 toolchain/core.a toolchain/CORE_TAG ./toolchain/
COPY toolchain/include ./toolchain/include
USER builder
ENV CM_TOOLCHAIN=/tmp/avr PORT=8080
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT}"]

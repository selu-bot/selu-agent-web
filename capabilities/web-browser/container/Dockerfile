# Stage 1: Build — compile protobuf stubs
FROM python:3.12-slim-bookworm AS builder

WORKDIR /build

COPY requirements-build.txt ./
RUN pip install --no-cache-dir -r requirements-build.txt

COPY capability.proto .
RUN python -m grpc_tools.protoc \
    --proto_path=. \
    --python_out=. \
    --grpc_python_out=. \
    capability.proto

# Stage 2: Runtime — Python, Firefox and text recognition, nothing else.
# Firefox runs natively on amd64 and arm64 and is let in where headless
# Chromium is taken for a robot.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Firefox with the libraries and fonts it needs.  tesseract reads the text
# in pictures and scanned pages (read_document) with its German model,
# which reads English as well; it is run as a program, on a picture it is
# handed.  The server mounts the person's private store over /store; a
# fresh volume takes the owner of the directory it is mounted over, so it
# has to be there and belong to the user the container runs as.
RUN playwright install --with-deps firefox \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-deu \
    # The model that guesses how a page is turned: never asked for.
    && rm -f /usr/share/tesseract-ocr/*/tessdata/osd.traineddata \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /store && chown 1000:1000 /store

# Copy generated gRPC stubs from builder
COPY --from=builder /build/capability_pb2.py /build/capability_pb2_grpc.py ./

# Copy application code
COPY attachments.py browser.py consent.py obstacles.py pagejs.py pictures.py plain.py reader.py render.py search.py sessions.py tools.py web.py server.py ./

# Writable home for the Firefox profile, caches and downloads: the server
# mounts the root file system read-only.
ENV HOME=/home/browser
RUN mkdir -p /home/browser/.browser-runtime && chown -R 1000:1000 /home/browser
VOLUME /home/browser

EXPOSE 50051

USER 1000:1000

CMD ["python", "server.py"]

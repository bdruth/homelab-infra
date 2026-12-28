FROM python:3.13.18-alpine3.23@sha256:f9a9704946281a492ad813560c8fd26d81bd9b81197db8acea2c0e46d18b713d

WORKDIR /app

COPY apk-packages.amd64.txt /tmp/fission-apk-packages.txt
RUN xargs apk add --no-cache < /tmp/fission-apk-packages.txt \
    && rm /tmp/fission-apk-packages.txt

COPY build-requirements.txt requirements.txt urllib3-requirements.txt /app/
RUN pip3 install --require-hashes --only-binary=:all: --target /tmp/fission-build-tools -r build-requirements.txt \
    && PYTHONPATH=/tmp/fission-build-tools pip3 install --no-build-isolation --require-hashes -r requirements.txt \
    && rm -rf /tmp/fission-build-tools

COPY *.py /app/

ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python3"]
CMD ["server.py"]

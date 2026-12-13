FROM ghcr.io/home-assistant/base:3.24

# Pin of https://github.com/akrutschergm/planned-heating
ARG APP_VERSION=0.7.0
ARG APP_REPOSITORY=akrutschergm/planned-heating

RUN apk add --no-cache python3 py3-pip

WORKDIR /code

RUN python3 -c "import urllib.request; urllib.request.urlretrieve('https://github.com/${APP_REPOSITORY}/archive/refs/tags/v${APP_VERSION}.tar.gz', '/tmp/app.tar.gz')" \
    && mkdir -p /tmp/app \
    && tar -xzf /tmp/app.tar.gz -C /tmp/app --strip-components=1 \
    && pip install --no-cache-dir --break-system-packages -r /tmp/app/requirements.txt \
    && cp -a /tmp/app/src/. /code/ \
    && rm -rf /tmp/app /tmp/app.tar.gz

COPY run.sh /
RUN sed -i 's/\r$//' /run.sh && chmod a+x /run.sh

CMD [ "/run.sh" ]

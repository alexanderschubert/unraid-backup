# Schritt 1: restic als geprüfte Programmdatei holen (Version und Prüfsumme sind festgelegt)
FROM alpine:3.20 AS tools
ARG TARGETARCH=amd64
ARG RESTIC_VERSION=0.20.0
ARG RESTIC_SHA256_AMD64=0ccd9fa7885074a24603b051e01bf9bd8b5e45d6a1791e9d9887e9e9372107f7
ARG RESTIC_SHA256_ARM64=1188daded239bccb5952a01d2ad33e77a0d3dc34f9d9fc1e7fdda618d44938ef
RUN apk add --no-cache curl bzip2 \
 && case "$TARGETARCH" in \
      amd64) sum="$RESTIC_SHA256_AMD64" ;; \
      arm64) sum="$RESTIC_SHA256_ARM64" ;; \
      *) echo "Architektur $TARGETARCH wird nicht unterstützt" >&2; exit 1 ;; \
    esac \
 && curl -fsSL -o /tmp/restic.bz2 "https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}/restic_${RESTIC_VERSION}_linux_${TARGETARCH}.bz2" \
 && echo "$sum  /tmp/restic.bz2" | sha256sum -c - \
 && bunzip2 /tmp/restic.bz2 && install -m 0755 /tmp/restic /usr/local/bin/restic

FROM alpine:3.20
RUN apk add --no-cache python3 tar zstd pigz util-linux docker-cli libvirt-client cifs-utils nfs-utils samba-client age sqlite
COPY --from=tools /usr/local/bin/restic /usr/local/bin/restic
COPY app /app
ENV UB_CONFIG_DIR=/config UB_DEST=/backups UB_PORT=8787 PYTHONUNBUFFERED=1
EXPOSE 8787
VOLUME ["/config"]
CMD ["python3", "/app/server.py"]

# Schritt 1: restic als geprüfte Programmdatei holen (Version und Prüfsumme sind festgelegt)
FROM alpine:3.20 AS tools
ARG TARGETARCH=amd64
ARG RESTIC_VERSION=0.20.0
ARG RESTIC_SHA256_AMD64=0ccd9fa7885074a24603b051e01bf9bd8b5e45d6a1791e9d9887e9e9372107f7
ARG RESTIC_SHA256_ARM64=1188daded239bccb5952a01d2ad33e77a0d3dc34f9d9fc1e7fdda618d44938ef
ARG RCLONE_VERSION=1.76.1
ARG RCLONE_SHA256_AMD64=76e009a1d5d9325eeec3f9e0f6140c48f7b06a8cc66cec4d8ce8f1024ffa6c31
ARG RCLONE_SHA256_ARM64=3eef4b7ed3f71f9d8c37ab63939caafb35f61441819bb91c53b4ce5c1181c698
RUN apk add --no-cache curl bzip2 unzip \
 && case "$TARGETARCH" in \
      amd64) sum="$RESTIC_SHA256_AMD64" ;; \
      arm64) sum="$RESTIC_SHA256_ARM64" ;; \
      *) echo "Architektur $TARGETARCH wird nicht unterstützt" >&2; exit 1 ;; \
    esac \
 && curl -fsSL -o /tmp/restic.bz2 "https://github.com/restic/restic/releases/download/v${RESTIC_VERSION}/restic_${RESTIC_VERSION}_linux_${TARGETARCH}.bz2" \
 && echo "$sum  /tmp/restic.bz2" | sha256sum -c - \
 && bunzip2 /tmp/restic.bz2 && install -m 0755 /tmp/restic /usr/local/bin/restic \
 && case "$TARGETARCH" in amd64) rsum="$RCLONE_SHA256_AMD64" ;; arm64) rsum="$RCLONE_SHA256_ARM64" ;; esac \
 && curl -fsSL -o /tmp/rclone.zip "https://downloads.rclone.org/v${RCLONE_VERSION}/rclone-v${RCLONE_VERSION}-linux-${TARGETARCH}.zip" \
 && echo "$rsum  /tmp/rclone.zip" | sha256sum -c - \
 && unzip -j /tmp/rclone.zip "*/rclone" -d /tmp && install -m 0755 /tmp/rclone /usr/local/bin/rclone

FROM alpine:3.20
RUN apk add --no-cache python3 tar zstd pigz util-linux docker-cli libvirt-client cifs-utils nfs-utils samba-client age sqlite openssh-client tzdata
COPY --from=tools /usr/local/bin/restic /usr/local/bin/rclone /usr/local/bin/
COPY app /app
# Symbol im Unraid-Docker-Tab
LABEL net.unraid.docker.icon="https://raw.githubusercontent.com/alexanderschubert/unraid-backup-manager/main/assets/logo/icon-256.png" \
      net.unraid.docker.webui="http://[IP]:[PORT:8787]/"
ENV UB_CONFIG_DIR=/config UB_DEST=/backups UB_PORT=8787 PYTHONUNBUFFERED=1
EXPOSE 8787
VOLUME ["/config"]
CMD ["python3", "/app/server.py"]

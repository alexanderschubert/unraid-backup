FROM alpine:3.20
RUN apk add --no-cache python3 tar zstd pigz util-linux docker-cli libvirt-client cifs-utils nfs-utils samba-client age sqlite
COPY app /app
ENV UB_CONFIG_DIR=/config UB_DEST=/backups UB_PORT=8787 PYTHONUNBUFFERED=1
EXPOSE 8787
VOLUME ["/config"]
CMD ["python3", "/app/server.py"]

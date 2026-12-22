# Entwicklung: Branches und Images

| Branch | Zweck | Image |
|---|---|---|
| `main` | freigegebener Stand | `ghcr.io/alexanderschubert/unraid-backup-manager:latest` |
| `dev` | Stand zum Ausprobieren auf dem NAS | `ghcr.io/alexanderschubert/unraid-backup-manager:dev` |
| `feat/...`, `fix/...` | eine einzelne Änderung | wird nur beim Pull Request gebaut und geprüft |

## Ablauf

1. Von `dev` abzweigen: `git checkout dev && git pull && git checkout -b feat/name`.
2. Pull Request **nach `dev`**, CI (Tests + Image-Probelauf) muss grün sein.
3. Nach dem Merge entsteht `:dev`. Auf dem NAS ausprobieren:
   ```bash
   UB_IMAGE=ghcr.io/alexanderschubert/unraid-backup-manager:dev docker compose -f docker/docker-compose.yml up -d
   ```
   (Unraid-Template: Repository auf `…:dev` stellen.)
4. Passt alles: Pull Request **`dev` → `main`** als **Merge-Commit** (kein Squash). Daraus entsteht `:latest`.

Kleinigkeiten (Tippfehler): Pull Request direkt nach `main`, danach `main` in `dev` mergen.

## Tests lokal

```bash
docker run --rm -v "$PWD:/p:ro" alpine:3.20 sh -c 'apk add --no-cache python3 tar age zstd gzip >/dev/null && cp -r /p /w && cd /w && python3 tests/test_engine.py'
```

## Rescue-ISO

`sh rescue/build-iso.sh` (Docker nötig), danach als GitHub-Release hochladen.

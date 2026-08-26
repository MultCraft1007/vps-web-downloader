# VPS Web Downloader

Aplicação pessoal em FastAPI que analisa URLs públicas com `yt-dlp`, cria jobs
persistidos em SQLite e processa downloads de vídeo, áudio ou playlists em uma
fila FIFO com um único worker. A interface web acompanha o processamento e entrega
o resultado por download HTTP normal enquanto seu TTL estiver válido.

## Requisitos e instalação

- Python 3.11 ou superior;
- `ffmpeg` e `ffprobe` disponíveis no `PATH`, ou diretório/binário configurado por
  `VWD_FFMPEG_LOCATION`, para merge e conversão durante os jobs que precisarem;
- acesso de escrita ao diretório de dados configurado.

```console
python -m pip install -e ".[dev]"
```

A aplicação e a análise de URLs iniciam sem `ffmpeg`. A ausência dele causa erro
sanitizado quando um job exige merge, conversão ou outro pós-processamento.

## Configuração

| Variável | Padrão | Uso |
| --- | --- | --- |
| `VWD_DATA_DIR` | `data` | Diretório persistente do banco e dos resultados |
| `VWD_DATABASE_PATH` | `downloads.sqlite3` | SQLite; path relativo usa `VWD_DATA_DIR` |
| `VWD_APP_NAME` | `VPS Web Downloader` | Nome da aplicação |
| `VWD_WORKER_ENABLED` | `true` | Inicia o worker interno (`true/false`, `1/0`, `yes/no`, `on/off`) |
| `VWD_WORKER_POLL_INTERVAL` | `1.0` | Intervalo positivo, em segundos, da consulta à fila vazia |
| `VWD_FFMPEG_LOCATION` | não definido | Localização opcional usada pelo `yt-dlp` para `ffmpeg`/`ffprobe` |
| `VWD_JOB_TTL_MINUTES` | `60` | Minutos positivos em que um resultado pronto fica disponível |
| `VWD_CLEANUP_INTERVAL_SECONDS` | `60` | Segundos positivos entre limpezas automáticas |
| `VWD_MAX_QUEUE_SIZE` | `10` | Máximo global de jobs pendentes/ativos |
| `VWD_ANALYZE_RATE_LIMIT_PER_MINUTE` | `10` | Análises permitidas por IP a cada minuto |
| `VWD_JOB_RATE_LIMIT_PER_MINUTE` | `5` | Criações de job permitidas por IP a cada minuto |
| `VWD_MIN_FREE_DISK_GB` | `1.0` | Espaço livre mínimo antes do processamento; `0` desabilita |
| `VWD_TRUST_PROXY_HEADERS` | `false` | Confia em `CF-Connecting-IP` somente para peers permitidos |
| `VWD_TRUSTED_PROXY_HOSTS` | `127.0.0.1,::1` | Peers diretos autorizados para o header Cloudflare |

Configuração inválida interrompe a inicialização. Diretórios e schema SQLite são
criados idempotentemente no startup. Antes do worker de mídia iniciar, jobs
interrompidos são reconciliados e resultados vencidos são removidos.

## Execução e fluxo

```console
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Abra `http://127.0.0.1:8000/` no navegador. O fluxo é `analyze → POST /api/jobs →
queued → preparing → downloading → processing → ready → download`. Uma falha
termina o job em `error`, sem derrubar o worker. Há exatamente um consumidor
sequencial de mídia por processo da aplicação.

Endpoints:

- `GET /` — página inicial estática;
- `GET /health` — health check;
- `POST /api/analyze` — valida URL pública e retorna metadata normalizada;
- `GET /api/sites` — lista compatibilidade derivada dos extractors instalados;
- `POST /api/jobs` — cria um job individual ou de playlist em `queued`;
- `GET /api/jobs/{job_id}` — retorna estado, progresso, expiração e disponibilidade;
- `GET /api/jobs/{job_id}/download` — entrega somente resultado `ready` e não expirado.

Exemplos de criação:

```json
{"url":"https://example.com/video","media_type":"video","quality":"1080"}
```

```json
{"url":"https://example.com/video","media_type":"audio","audio_format":"mp3"}
```

As únicas qualidades públicas de vídeo são `best`, `1080`, `720`, `480` e `360`.
O limite significa a melhor resolução disponível até o valor escolhido. Os
formatos públicos de áudio são `mp3`, `m4a`, `opus` e `best`; a origem é sempre o
melhor áudio disponível, e `best` evita conversão desnecessária. “Baixar tudo”
processa a playlist sequencialmente e disponibiliza um ZIP com os itens concluídos.

Cada resultado usa `VWD_DATA_DIR/jobs/{job_id}/`. Templates, format selectors,
paths e demais argumentos do `yt-dlp` são definidos exclusivamente pelo backend.
O status e a entrega nunca expõem paths absolutos. O navegador guarda somente o
ID do job atual para recuperar polling ou download após um refresh.

## Runtime de produção (VPS Linux)

O baseline de deploy usa `systemd + venv`, sem Docker. Instale no sistema Python
3.11+, `ffmpeg`, `ffprobe` e `cloudflared` pelos repositórios oficiais adequados à
distribuição. O projeto usa a API Python do `yt-dlp`; o grupo oficial `default`
instala as dependências de rede/extractor mantidas para a versão escolhida. Depois,
como administrador:

```console
useradd --system --home /nonexistent --shell /usr/sbin/nologin vps-web-downloader
install -d -o root -g root /opt/vps-web-downloader
# copie o projeto para /opt/vps-web-downloader
python3 -m venv /opt/vps-web-downloader/.venv
/opt/vps-web-downloader/.venv/bin/pip install /opt/vps-web-downloader
/opt/vps-web-downloader/.venv/bin/pip install "yt-dlp[default]>=2025.1.15"
install -m 0600 deploy/systemd/vps-web-downloader.env.example /etc/vps-web-downloader.env
install -m 0644 deploy/systemd/vps-web-downloader.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now vps-web-downloader
```

Antes de iniciar o serviço, o `ExecStartPre` executa:

```console
sudo -u vps-web-downloader /opt/vps-web-downloader/.venv/bin/python scripts/preflight.py
```

Ele confirma a versão do Python, import do `yt-dlp`, execução de `ffmpeg` e
`ffprobe`, escrita em `VWD_DATA_DIR` e inicialização/integridade do SQLite. Se os
binários de mídia não estiverem no `PATH`, `VWD_FFMPEG_LOCATION` pode apontar para
o diretório que contém ambos ou para um deles (o par deve estar no mesmo diretório).

O serviço reinicia após falhas, inicia no boot e grava logs no journal:

```console
systemctl status vps-web-downloader
journalctl -u vps-web-downloader -f
```

O processo HTTP escuta somente `127.0.0.1:8000`, executa um único worker interno e
mantém dados em `/var/lib/vps-web-downloader`. O Uvicorn não interpreta headers de
proxy: a aplicação só aceita `CF-Connecting-IP` quando o peer direto está na allowlist.
Valide `systemctl status`, os logs e um reboot controlado na VPS real antes de
considerar a execução persistente validada.

## Cloudflare Tunnel

Para desenvolvimento/personal MVP sem hostname estável, um Quick Tunnel pode ser
iniciado localmente enquanto a aplicação estiver ativa:

```console
cloudflared tunnel --url http://127.0.0.1:8000
```

A URL gerada é temporária e o modo Quick Tunnel não deve ser usado quando houver
um `config.yml` ativo no diretório padrão do `cloudflared`. Para um hostname estável,
crie um Named Tunnel na conta
Cloudflare, copie `deploy/cloudflare/config.yml.example` para o local de configuração,
substitua apenas o UUID e hostname, instale o serviço oficial do `cloudflared` e
mantenha o JSON de credenciais fora do repositório. A regra final `http_status:404`
é obrigatória para ingress não reconhecido.

Referências operacionais oficiais: [dependências do yt-dlp](https://github.com/yt-dlp/yt-dlp#dependencies),
[Quick Tunnels](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/),
[túnel gerenciado localmente](https://developers.cloudflare.com/tunnel/advanced/local-management/)
e [cloudflared como serviço Linux](https://developers.cloudflare.com/tunnel/advanced/local-management/as-a-service/linux/).

Depois de provisionar o túnel, valide pela URL HTTPS pública: `/`, `/health`, análise,
criação/polling de job e download. Não abra a porta 8000 no firewall; o túnel
conecta ao origin loopback. Headers de IP do proxy só devem ser confiados quando o
peer imediato estiver na allowlist configurada. A URL aleatória do túnel não é
autenticação nem substitui SSRF, rate limit, limite de fila ou isolamento de storage.

## Segurança e limitações

URLs são revalidadas na criação do job. A proteção SSRF bloqueia destinos locais,
privados e não públicos, inclusive após DNS e redirects. O transporte seguro
desativa proxies herdados, restringe resoluções aprovadas e serializa a proteção
DNS process-global. Isolamento de rede e política de egress continuam recomendados
em produção.

A fila é SQLite e foi desenhada para o MVP monolítico, com um worker por processo.
Não execute múltiplas instâncias da aplicação esperando concorrência distribuída.
Resultados expiram e são removidos automaticamente. Os arquivos de deploy são uma
configuração reproduzível, mas não provisionam uma VPS, domínio, credenciais ou
túnel automaticamente.

## Verificação

```console
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m compileall -q app tests
```

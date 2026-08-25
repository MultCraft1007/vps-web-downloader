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

## Segurança e limitações

URLs são revalidadas na criação do job. A proteção SSRF bloqueia destinos locais,
privados e não públicos, inclusive após DNS e redirects. O transporte seguro
desativa proxies herdados, restringe resoluções aprovadas e serializa a proteção
DNS process-global. Isolamento de rede e política de egress continuam recomendados
em produção.

A fila é SQLite e foi desenhada para o MVP monolítico, com um worker por processo.
Não execute múltiplas instâncias da aplicação esperando concorrência distribuída.
Resultados expiram e são removidos automaticamente. Rate limiting, limite rígido
de fila, guarda de espaço livre, autenticação, serviço de produção e Cloudflare
Tunnel não fazem parte deste pacote.

## Verificação

```console
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m compileall -q app tests
```

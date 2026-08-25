# VPS Web Downloader

Aplicação pessoal em FastAPI que analisa URLs públicas com `yt-dlp`, cria jobs
persistidos em SQLite e processa downloads de vídeo ou áudio em uma fila FIFO
com um único worker. Os resultados ficam armazenados internamente; a entrega HTTP
do arquivo ao navegador ainda não faz parte deste pacote.

## Requisitos e instalação

- Python 3.11 ou superior;
- `ffmpeg` e `ffprobe` disponíveis no `PATH`, ou diretório/binário configurado por
  `VWD_FFMPEG_LOCATION`, para merge e conversão durante os jobs que precisarem;
- acesso de escrita ao diretório de dados configurado.

```console
python -m pip install -e ".[dev]"
```

A aplicação e a análise de URLs iniciam sem `ffmpeg`. A ausência dele só causa
erro sanitizado em um job que realmente exija merge ou pós-processamento.

## Configuração

| Variável | Padrão | Uso |
| --- | --- | --- |
| `VWD_DATA_DIR` | `data` | Diretório persistente do banco e dos resultados |
| `VWD_DATABASE_PATH` | `downloads.sqlite3` | SQLite; path relativo usa `VWD_DATA_DIR` |
| `VWD_APP_NAME` | `VPS Web Downloader` | Nome da aplicação |
| `VWD_WORKER_ENABLED` | `true` | Inicia o worker interno (`true/false`, `1/0`, `yes/no`, `on/off`) |
| `VWD_WORKER_POLL_INTERVAL` | `1.0` | Intervalo positivo, em segundos, da consulta à fila vazia |
| `VWD_FFMPEG_LOCATION` | não definido | Localização opcional usada pelo `yt-dlp` para `ffmpeg`/`ffprobe` |

Configuração inválida do worker interrompe a inicialização. Diretórios e schema
SQLite são criados idempotentemente no startup.

## Execução e fluxo

```console
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

O fluxo é `analyze → POST /api/jobs → queued → preparing → downloading →
processing → ready`. Uma falha termina o job em `error`, sem derrubar o worker.
Há exatamente um consumidor sequencial por processo da aplicação.

Endpoints:

- `GET /` — página inicial estática;
- `GET /health` — health check;
- `POST /api/analyze` — valida URL pública e retorna metadata normalizada;
- `POST /api/jobs` — cria um job validado e o deixa em `queued`;
- `GET /api/jobs/{job_id}` — retorna estado, progresso, mensagem e disponibilidade.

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
melhor áudio disponível, e `best` evita conversão desnecessária.

Cada resultado usa `VWD_DATA_DIR/jobs/{job_id}/`. Templates, format selectors,
paths e demais argumentos do `yt-dlp` são definidos exclusivamente pelo backend.
O endpoint de status nunca expõe o path absoluto. Ainda não existe endpoint para
baixar o resultado pelo navegador.

## Segurança e limitações

URLs são revalidadas na criação do job. A proteção SSRF bloqueia destinos locais,
privados e não públicos, inclusive após DNS e redirects. O transporte seguro
desativa proxies herdados, restringe resoluções aprovadas e serializa a proteção
DNS process-global. Isolamento de rede e política de egress continuam recomendados
em produção.

A fila é SQLite e foi desenhada para o MVP monolítico, com um worker por processo.
Não execute múltiplas instâncias da aplicação esperando concorrência distribuída.
Playlist completa, ZIP, cleanup/TTL, rate limiting, polling de frontend e entrega
HTTP de arquivos estão fora deste pacote.

## Verificação

```console
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m compileall -q app tests
```

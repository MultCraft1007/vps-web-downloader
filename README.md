# VPS Web Downloader

Fundação de uma aplicação pessoal para analisar URLs de mídia com FastAPI e
`yt-dlp`. Esta etapa identifica conteúdo individual ou playlist e persiste a
estrutura de jobs em SQLite. A análise consulta somente metadados: ela não baixa
mídia.

## Requisitos e instalação

- Python 3.11 ou superior
- acesso do processo ao diretório de dados configurado

```console
python -m pip install -e ".[dev]"
```

## Configuração

| Variável | Padrão | Uso |
| --- | --- | --- |
| `VWD_DATA_DIR` | `data` | Diretório persistente de dados |
| `VWD_DATABASE_PATH` | `downloads.sqlite3` | Banco SQLite; paths relativos usam `VWD_DATA_DIR` |
| `VWD_APP_NAME` | `VPS Web Downloader` | Nome configurável da aplicação |

Diretórios e schema SQLite são criados idempotentemente durante a inicialização.

## Execução

```console
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Endpoints disponíveis:

- `GET /` — página inicial estática;
- `GET /health` — health check;
- `POST /api/analyze` — valida uma URL pública HTTP/HTTPS e retorna metadados
  normalizados de vídeo ou playlist, sem iniciar download.

Exemplo de payload:

```json
{"url": "https://example.com/media"}
```

## Escopo e limitações

Este pacote não implementa download, conversão, fila, worker, progresso ou
expiração. A proteção SSRF bloqueia hosts locais e endereços não públicos após
resolução DNS. Nesta proteção inicial, o endereço DNS não é fixado (pinned) para
a requisição posterior e redirects feitos pelo extrator não são revalidados;
esses controles devem ser reforçados antes de operar em ambiente hostil.

## Verificação

```console
pytest
ruff check .
ruff format --check .
mypy
python -m compileall -q app tests
```

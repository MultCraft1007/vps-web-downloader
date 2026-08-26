# VPS Deployment Report

Data da auditoria: 2026-08-26  
Branch: `gauntlet/vps-deployment`

Este relatório registra somente evidências realmente obtidas. O core do MVP não foi
reimplementado nem alterado. A implantação permanente não pôde ser executada porque este
ambiente não possui um alvo SSH configurado nem credenciais/autorização de uma conta e domínio
Cloudflare. Validações dependentes desses acessos estão marcadas como bloqueadas ou não
executadas.

## Environment

### VPS final

| Item | Evidência |
| --- | --- |
| VPS OS | Not Executed — VPS não fornecida/acessível |
| Arquitetura | Not Executed — VPS não fornecida/acessível |
| Python | Not Executed na VPS |
| yt-dlp | Not Executed na VPS |
| ffmpeg | Not Executed na VPS |
| ffprobe | Not Executed na VPS |
| cloudflared | Not Executed na VPS |

### Estação usada para auditoria local

| Item | Evidência |
| --- | --- |
| OS | Windows |
| Python | 3.14.3 |
| yt-dlp (biblioteca) | 2026.08.19 |
| ffmpeg / ffprobe | 9.0, instalados via WinGet; exigem `VWD_FFMPEG_LOCATION` nesta sessão |
| cloudflared | 2026.8.2 |
| Node.js | 24.14.0 |

A presença dessas ferramentas na estação local não é evidência de instalação na VPS.

## Repository State

* Branch auditado: `gauntlet/vps-deployment`.
* Commit antes da auditoria operacional: `f01315c906cfdacc26634e86d58c6f31f3fcd930`.
* Commit que criou a primeira versão deste relatório: `a453c96`.
* Snapshot submetido à revisão operacional independente (rodada 1): `f4807bf`.
* Commit de código após deployment: não aplicável — o deployment não foi executado e não houve
  mudança no core. Os commits acima alteram somente documentação/ledger.
* Modificações requeridas: somente documentação operacional e ledger Gauntlet.
* Baseline técnico observado: Python 3.11+, instalação por `pyproject.toml`, `systemd + venv`,
  dados em `/var/lib/vps-web-downloader`, aplicação em `/opt/vps-web-downloader` e origem
  `127.0.0.1:8000`.

## Runtime Preflight

| Check | VPS final | Evidência local |
| --- | --- | --- |
| Python compatível | Not Executed | Pass — 3.14.3, mínimo 3.11 |
| Import/versionamento do yt-dlp | Not Executed | Pass — 2026.08.19 |
| ffmpeg | Not Executed | Pass com `VWD_FFMPEG_LOCATION` explícito |
| ffprobe | Not Executed | Pass com `VWD_FFMPEG_LOCATION` explícito |
| `DATA_DIR` gravável | Not Executed | Pass no diretório local de teste |
| SQLite inicializável e íntegro | Not Executed | Pass no banco local de teste |

Execução local sem `VWD_FFMPEG_LOCATION`: **Fail** para ffmpeg/ffprobe, pois os binários não
estão no `PATH` deste shell. Após configurar a variável com o diretório da instalação WinGet, o
mesmo `python scripts/preflight.py` passou em todos os seis checks. Isso confirma o comportamento
do preflight, não o runtime Linux final.

## systemd

| Item | Status |
| --- | --- |
| Unit revisada | Pass — configuração versionada inspecionada |
| Installed | Not Executed — sem acesso à VPS |
| Enabled | Not Executed — sem acesso à VPS |
| Started | Not Executed — sem acesso à VPS |
| Restart validated | Not Executed — sem acesso à VPS |
| Logout persistence validated | Not Executed — sem acesso à VPS |
| Reboot validated | Not Executed — exige VPS e autorização de reboot |

A unit mantém Uvicorn em `127.0.0.1:8000`, usa usuário/grupo dedicado, executa o preflight antes
do start, grava no journal, reinicia em falha e limita escrita a
`/var/lib/vps-web-downloader`. Na VPS é obrigatório confirmar que o grupo do serviço existe, que
o venv é legível/executável pelo usuário e que os paths da distribuição coincidem com a unit.

## Cloudflare Tunnel

| Item | Status |
| --- | --- |
| Tipo pretendido | Named Tunnel |
| Exemplo de ingress | Pass — `cloudflared tunnel --config deploy/cloudflare/config.yml.example ingress validate` retornou `OK` |
| Configured | Not Executed — sem conta/domínio/credenciais autorizados |
| Service enabled | Not Executed — sem acesso à VPS |
| HTTPS public access | Not Executed — hostname não provisionado |
| Health validated | Not Executed — hostname não provisionado |

A descoberta redigida encontrou o cliente `cloudflared`, mas nenhum certificado de conta,
credential JSON, configuração ativa ou variável Cloudflare. Nenhuma credencial foi lida,
copiada, criada ou incluída no repositório.

## Public E2E

| Cenário | Status | Motivo |
| --- | --- | --- |
| Homepage | Not Executed | Sem URL pública permanente |
| Health | Not Executed | Sem URL pública permanente |
| Analysis | Not Executed | Sem URL pública permanente |
| Video Best | Not Executed | Sem VPS/tunnel |
| Explicit Resolution (720p, altura <= 720) | Not Executed | Sem VPS/tunnel e fonte real final |
| MP3 | Not Executed | Sem VPS/tunnel |
| Playlist Item | Not Executed | Sem VPS/tunnel |
| Playlist ZIP | Not Executed | Sem VPS/tunnel |
| Refresh Recovery | Not Executed | Sem URL pública permanente |
| Browser Download | Not Executed | Sem URL pública permanente |

As validações locais históricas registradas em `RELATORIO_IMPLEMENTACAO_PRD.md` continuam úteis
como evidência de implementação, mas não foram promovidas a evidência de produção.

## Operational Guards

| Proteção | Testes automatizados locais | VPS final |
| --- | --- | --- |
| Queue limit | Pass dentro da suíte de 291 testes | Not Executed |
| Rate limit | Pass dentro da suíte de 291 testes | Not Executed |
| Disk guard | Pass dentro da suíte de 291 testes | Not Executed |
| TTL | Pass dentro da suíte de 291 testes | Not Executed |
| Cleanup | Pass dentro da suíte de 291 testes | Not Executed |

Nenhuma configuração de produção foi temporariamente reduzida porque não houve acesso à VPS.

## Automated Tests

Comandos executados nesta auditoria:

| Comando | Resultado |
| --- | --- |
| `python -m pytest -q` | Pass — 291 testes; 1 aviso de depreciação externo do Starlette/TestClient |
| `python -m pytest tests/test_runtime.py -q` | Pass — 4 testes |
| `python -m ruff check .` | Pass — `All checks passed!` |
| `python -m ruff format --check .` | Pass — 46 arquivos formatados na reexecução independente do snapshot `f4807bf` |
| `python -m mypy` | Pass — 19 arquivos-fonte, sem issues |
| `python -m compileall -q app tests scripts` | Pass |
| `node --check app/static/app.js` | Pass |
| `git diff --check` | Pass; aviso local de normalização LF/CRLF no ledger |
| `python scripts/preflight.py` | Fail inicial para ffmpeg/ffprobe fora do `PATH`; Pass integral após `VWD_FFMPEG_LOCATION` explícito |
| `cloudflared tunnel --config deploy/cloudflare/config.yml.example ingress validate` | Pass — `OK` |

A suíte P0 ainda precisa ser repetida no ambiente Linux final.

## Code Changes Required

No core code changes required.

A auditoria não encontrou regressão ou impedimento de deployment que justificasse alteração de
código. Foram criados apenas este relatório e a entrada correspondente no ledger de execução.

## Acceptance Criteria

| Critério | Status | Evidência/impedimento |
| --- | --- | --- |
| AC-01 — preflight na VPS | Blocked | Sem acesso à VPS |
| AC-02 — systemd inicia e health local | Blocked | Sem acesso à VPS |
| AC-03 — persiste após logout SSH | Blocked | Sem sessão SSH/VPS |
| AC-04 — restart preserva estado | Blocked | Sem acesso à VPS |
| AC-05 — reboot e auto-start | Blocked | Sem VPS e autorização de reboot |
| AC-06 — Named Tunnel serve HTTPS | Blocked | Sem conta/domínio/credenciais Cloudflare |
| AC-07 — health público | Blocked | Sem hostname público |
| AC-08 — análise pública | Blocked | Sem hostname público |
| AC-09 — vídeo público e browser download | Blocked | Sem VPS/tunnel |
| AC-10 — resolução explícita <= 720p | Blocked | Sem VPS/tunnel e execução real final |
| AC-11 — MP3 público | Blocked | Sem VPS/tunnel |
| AC-12 — item de playlist | Blocked | Sem VPS/tunnel |
| AC-13 — playlist ZIP | Blocked | Sem VPS/tunnel |
| AC-14 — recuperação após refresh | Blocked | Sem ambiente público |
| AC-15 — queue capacity em produção | Blocked | Sem ambiente final |
| AC-16 — rate limit em produção | Blocked | Sem ambiente final |
| AC-17 — disk guard em produção | Blocked | Sem ambiente final |
| AC-18 — TTL/cleanup em produção | Blocked | Sem ambiente final |
| AC-19 — suíte P0 na configuração final | Blocked | Executada localmente, não na VPS Linux final |

## Remaining Issues

Para continuar, é necessário fornecer por um canal seguro:

1. alvo SSH da VPS e método de autenticação já instalado nesta estação, com acesso `sudo`;
2. confirmação da distribuição/arquitetura ou permissão para descobri-las via SSH;
3. autorização explícita para instalar pacotes, usuário de serviço e unit `systemd`;
4. autorização explícita para o reboot de validação e janela aceitável;
5. conta/domínio Cloudflare disponíveis, Named Tunnel existente ou autorização para criá-lo;
6. credencial/tunnel token disponibilizado fora do Git e hostname escolhido;
7. autorização para executar downloads públicos controlados e testes temporários de limites/TTL.

Depois do acesso, ainda devem ser coletadas evidências de preflight Linux, start/restart/logout,
reboot, journal, SQLite/Data Dir, serviço cloudflared, HTTPS, E2E público, resolução <=720p,
playlist, refresh, guardrails, TTL/cleanup e suíte P0 final.

## Final Status

Public MVP: NOT READY

Motivo: o artefato local está íntegro e os arquivos de deployment foram auditados, mas não há
evidência de instalação na VPS, serviço persistente, Named Tunnel permanente nem E2E público.

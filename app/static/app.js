"use strict";

(() => {
  const API = { analyze: "/api/analyze", jobs: "/api/jobs", sites: "/api/sites" };
  const STORAGE_KEY = "vwd.currentJobId";
  const POLL_INTERVAL_MS = 1500;
  const MAX_TRANSIENT_POLL_ERRORS = 3;
  const VIDEO_LABELS = { best: "Melhor disponível", "1080": "Até 1080p", "720": "Até 720p", "480": "Até 480p", "360": "Até 360p" };
  const AUDIO_LABELS = { mp3: "MP3", m4a: "M4A", opus: "Opus", best: "Melhor original" };
  const STATE_LABELS = { queued: "Na fila", preparing: "Preparando", downloading: "Baixando", processing: "Processando", ready: "Pronto", error: "Erro", expired: "Expirado" };
  const TERMINAL_STATES = new Set(["ready", "error", "expired"]);
  const byId = (id) => document.getElementById(id);
  const ui = {
    form: byId("analyze-form"), url: byId("media-url"), analyzeButton: byId("analyze-button"), formError: byId("form-error"),
    workspace: byId("workspace"), loading: byId("analysis-loading"), result: byId("analysis-result"), single: byId("single-result"), playlist: byId("playlist-result"),
    resultKicker: byId("result-kicker"), resultTitle: byId("result-title"), resultMeta: byId("result-meta"), newAnalysis: byId("new-analysis"),
    jobPanel: byId("job-panel"), jobShortId: byId("job-short-id"), jobTitle: byId("job-title"), jobMessage: byId("job-message"), progressBar: byId("progress-bar"),
    jobSummary: byId("job-summary"), jobExpiry: byId("job-expiry"), downloadLink: byId("download-link"), dismissJob: byId("dismiss-job"),
    sitesDetails: byId("supported-sites"), sitesWarning: byId("sites-warning"), sitesStatus: byId("sites-status"), sitesSearch: byId("sites-search"), sitesList: byId("sites-list"),
  };
  let analyzedUrl = "";
  let pollTimer = null;
  let pollGeneration = 0;
  let transientPollErrors = 0;
  let supportedSites = [];
  let sitesLoaded = false;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function safeError(payload, fallback) {
    const detail = payload && payload.detail;
    if (detail && typeof detail.message === "string") return detail.message;
    if (typeof detail === "string") return detail;
    return fallback;
  }

  async function requestJson(url, options = {}) {
    const response = await fetch(url, { headers: { "Content-Type": "application/json", ...(options.headers || {}) }, ...options });
    let body = null;
    try { body = await response.json(); } catch (_) { /* sanitized fallback below */ }
    if (!response.ok) {
      const error = new Error(safeError(body, "Não foi possível concluir a solicitação."));
      error.status = response.status;
      throw error;
    }
    return body;
  }

  function showError(message) { ui.formError.textContent = message; ui.formError.hidden = false; }
  function clearError() { ui.formError.textContent = ""; ui.formError.hidden = true; }

  function setAnalyzing(active) {
    ui.workspace.hidden = false; ui.loading.hidden = !active; ui.result.hidden = true; ui.jobPanel.hidden = true;
    ui.analyzeButton.disabled = active; ui.url.disabled = active;
    ui.analyzeButton.querySelector(".button-label").textContent = active ? "Analisando…" : "Analisar";
    ui.form.setAttribute("aria-busy", String(active));
  }

  function durationLabel(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return null;
    const total = Math.round(seconds), hours = Math.floor(total / 3600), minutes = Math.floor((total % 3600) / 60), secs = total % 60;
    return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}` : `${minutes}:${String(secs).padStart(2, "0")}`;
  }

  function metadataLine(media) { return [media.author, durationLabel(media.duration)].filter(Boolean).join(" · "); }

  function setOptions(select, values, labels) {
    select.replaceChildren();
    values.forEach((value) => {
      const option = document.createElement("option"); option.value = value; option.textContent = labels[value] || value; select.append(option);
    });
  }

  function makeConfigControls(videoOptions, onSubmit, submitLabel) {
    const wrap = el("div", "media-controls"), title = el("p", "control-title", "Configurar saída"), tabs = el("div", "choice-tabs");
    tabs.setAttribute("role", "group"); tabs.setAttribute("aria-label", "Tipo de saída");
    const videoTab = el("button", "", "Vídeo"), audioTab = el("button", "", "Áudio"), field = el("div", "field"), label = el("label", "", "Qualidade de vídeo"), select = document.createElement("select"), submit = el("button", "button primary", submitLabel);
    const selectId = `option-${Math.random().toString(36).slice(2)}`;
    select.id = selectId; label.htmlFor = selectId; videoTab.type = audioTab.type = submit.type = "button";
    let mediaType = "video";
    const qualities = Array.isArray(videoOptions) && videoOptions.length ? videoOptions.filter((value) => Object.hasOwn(VIDEO_LABELS, value)) : ["best"];
    function choose(type) {
      mediaType = type;
      const video = type === "video";
      videoTab.setAttribute("aria-pressed", String(video)); audioTab.setAttribute("aria-pressed", String(!video));
      label.textContent = video ? "Qualidade de vídeo" : "Formato de áudio";
      setOptions(select, video ? qualities : Object.keys(AUDIO_LABELS), video ? VIDEO_LABELS : AUDIO_LABELS);
    }
    videoTab.addEventListener("click", () => choose("video")); audioTab.addEventListener("click", () => choose("audio"));
    submit.addEventListener("click", () => onSubmit({ mediaType, option: select.value, button: submit }));
    choose("video"); tabs.append(videoTab, audioTab); field.append(label, select); wrap.append(title, tabs, field, submit);
    return wrap;
  }

  function mediaVisual(thumbnail, title) {
    const visual = el("div", "media-visual");
    if (typeof thumbnail === "string" && /^https?:\/\//i.test(thumbnail)) {
      const image = document.createElement("img"); image.src = thumbnail; image.alt = title ? `Capa de ${title}` : "Capa da mídia"; image.loading = "lazy"; image.decoding = "async"; image.referrerPolicy = "no-referrer";
      image.addEventListener("error", () => { image.remove(); visual.classList.add("no-image"); }); visual.append(image);
    } else visual.classList.add("no-image");
    return visual;
  }

  function createPayload(url, choice, isPlaylist = false) {
    const payload = { url, media_type: choice.mediaType };
    if (choice.mediaType === "video") payload.quality = choice.option; else payload.audio_format = choice.option;
    if (isPlaylist) payload.is_playlist = true;
    return payload;
  }

  async function createJob(url, choice, isPlaylist = false) {
    choice.button.disabled = true; clearError();
    try {
      const job = await requestJson(API.jobs, { method: "POST", body: JSON.stringify(createPayload(url, choice, isPlaylist)) });
      localStorage.setItem(STORAGE_KEY, job.job_id);
      showJob(job.job_id, { status: job.status || "queued", progress: null, message: "Job criado. Aguardando a VPS." });
      startPolling(job.job_id, true);
    } catch (error) {
      showError(error.message); ui.formError.scrollIntoView({ behavior: "smooth", block: "center" });
    } finally { choice.button.disabled = false; }
  }

  function renderSingle(media) {
    ui.single.replaceChildren(); ui.playlist.replaceChildren();
    const card = el("div", "media-card"); card.append(mediaVisual(media.thumbnail, media.title));
    card.append(makeConfigControls(media.video_options, (choice) => createJob(analyzedUrl, choice), "Criar download")); ui.single.append(card);
  }

  function openItemDialog(item, index) {
    const backdrop = el("div", "dialog-backdrop"), dialog = el("section", "dialog"), close = el("button", "button ghost", "Cancelar");
    const previousFocus = document.activeElement;
    backdrop.setAttribute("role", "presentation"); dialog.setAttribute("role", "dialog"); dialog.setAttribute("aria-modal", "true"); dialog.setAttribute("aria-labelledby", "item-dialog-title");
    const title = el("h2", "", item.title || "Item da playlist"); title.id = "item-dialog-title"; close.type = "button";
    const controls = makeConfigControls(item.video_options, async (choice) => { closeDialog(); await createJob(item.url, choice); }, "Baixar este item");
    function closeDialog() {
      document.removeEventListener("keydown", handleDialogKeydown); backdrop.remove();
      if (previousFocus instanceof HTMLElement && previousFocus.isConnected) previousFocus.focus();
    }
    function handleDialogKeydown(event) {
      if (event.key === "Escape") { event.preventDefault(); closeDialog(); return; }
      if (event.key !== "Tab") return;
      const focusable = [...dialog.querySelectorAll("button:not([disabled]), select:not([disabled]), input:not([disabled]), a[href]")];
      if (!focusable.length) return;
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }
    close.addEventListener("click", closeDialog); backdrop.addEventListener("click", (event) => { if (event.target === backdrop) closeDialog(); });
    document.addEventListener("keydown", handleDialogKeydown);
    dialog.append(el("p", "eyebrow", `ITEM ${String(index + 1).padStart(2, "0")}`), title, controls, close); backdrop.append(dialog); document.body.append(backdrop); close.focus();
  }

  function renderPlaylist(media) {
    ui.single.replaceChildren(); ui.playlist.replaceChildren();
    const items = Array.isArray(media.items) ? media.items : [], config = el("div", "playlist-config");
    const fullControls = makeConfigControls(media.video_options, (choice) => createJob(analyzedUrl, choice, true), "Baixar tudo em ZIP");
    while (fullControls.firstChild) config.append(fullControls.firstChild);
    ui.playlist.append(config);
    const list = el("div", "playlist-list");
    items.forEach((item, index) => {
      const row = el("article", "playlist-item"), info = el("div", "item-info"), action = el("button", "button ghost item-action", "Configurar item");
      row.append(el("span", "item-number", String(index + 1).padStart(2, "0")));
      info.append(el("h3", "", item.title || `Item ${index + 1}`)); info.append(el("p", "", metadataLine(item) || "Metadados parciais"));
      action.type = "button"; action.disabled = !(typeof item.url === "string" && /^https?:\/\//i.test(item.url));
      if (action.disabled) action.title = "Este item não possui URL processável.";
      action.addEventListener("click", () => openItemDialog(item, index)); row.append(info, action); list.append(row);
    });
    if (items.length) ui.playlist.append(list); else ui.playlist.append(el("p", "playlist-empty", "A playlist foi identificada, mas nenhum item pôde ser listado."));
  }

  function renderAnalysis(media) {
    ui.loading.hidden = true; ui.result.hidden = false; ui.jobPanel.hidden = true;
    const playlist = media.type === "playlist";
    ui.resultKicker.textContent = playlist ? "PLAYLIST DETECTADA" : "CONTEÚDO DETECTADO";
    ui.resultTitle.textContent = media.title || (playlist ? "Playlist sem título" : "Conteúdo sem título");
    ui.resultMeta.textContent = playlist ? `${Array.isArray(media.items) ? media.items.length : 0} itens encontrados` : (metadataLine(media) || "Metadados disponíveis");
    if (playlist) renderPlaylist(media); else renderSingle(media);
    ui.workspace.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function analyze(event) {
    event.preventDefault(); clearError();
    const url = ui.url.value.trim();
    if (!url) { showError("Cole uma URL para continuar."); ui.url.focus(); return; }
    analyzedUrl = url; setAnalyzing(true);
    try { renderAnalysis(await requestJson(API.analyze, { method: "POST", body: JSON.stringify({ url }) })); }
    catch (error) { ui.workspace.hidden = true; showError(error.message); }
    finally { ui.analyzeButton.disabled = false; ui.url.disabled = false; ui.analyzeButton.querySelector(".button-label").textContent = "Analisar"; }
  }

  function progressValue(value) { return typeof value === "number" && Number.isFinite(value) ? Math.min(100, Math.max(0, value)) : null; }

  function showJob(jobId, job) {
    ui.workspace.hidden = false; ui.loading.hidden = true; ui.result.hidden = true; ui.jobPanel.hidden = false;
    const status = STATE_LABELS[job.status] ? job.status : "queued", progress = progressValue(job.progress);
    ui.jobPanel.className = `job-panel${TERMINAL_STATES.has(status) ? " terminal" : ""}${status === "error" || status === "expired" ? " error" : ""}`;
    ui.jobShortId.textContent = jobId.slice(0, 8).toUpperCase(); ui.jobTitle.textContent = STATE_LABELS[status];
    ui.jobMessage.textContent = job.message || (progress === null && status === "downloading" ? "Baixando…" : STATE_LABELS[status]);
    const track = ui.progressBar.parentElement;
    if (progress === null && !TERMINAL_STATES.has(status)) { track.classList.add("indeterminate"); track.setAttribute("aria-valuetext", "Progresso indisponível"); track.removeAttribute("aria-valuenow"); }
    else { track.classList.remove("indeterminate"); const shown = status === "ready" ? 100 : (progress || 0); ui.progressBar.style.width = `${shown}%`; track.setAttribute("aria-valuenow", String(Math.round(shown))); track.setAttribute("aria-valuetext", `${Math.round(shown)}%`); }
    const total = Number(job.playlist_total), completed = Number(job.playlist_completed), failed = Number(job.playlist_failed);
    if (Number.isFinite(total) && total > 0) {
      const completedCount = Number.isFinite(completed) ? completed : 0;
      const failureSummary = failed > 0 && typeof job.playlist_failure_summary === "string"
        ? job.playlist_failure_summary.replace(/[\u0000-\u001f\u007f]/g, " ").trim().slice(0, 300)
        : "";
      const fallbackFailure = failed > 0 ? `${failed} não puderam ser baixados.` : "";
      ui.jobSummary.textContent = `${completedCount} de ${total} itens concluídos. ${failureSummary || fallbackFailure}`.trim();
      ui.jobSummary.hidden = false;
    } else ui.jobSummary.hidden = true;
    if (job.expires_at && status === "ready") { const expires = new Date(job.expires_at); ui.jobExpiry.textContent = Number.isNaN(expires.valueOf()) ? "Arquivo temporário disponível por tempo limitado." : `Disponível até ${expires.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}.`; ui.jobExpiry.hidden = false; } else ui.jobExpiry.hidden = true;
    const available = status === "ready" && job.download_available === true;
    ui.downloadLink.href = available ? `${API.jobs}/${encodeURIComponent(jobId)}/download` : "#"; ui.downloadLink.hidden = !available; ui.dismissJob.hidden = !TERMINAL_STATES.has(status);
    if (status === "error" || status === "expired" || (status === "ready" && !available)) localStorage.removeItem(STORAGE_KEY);
    if (TERMINAL_STATES.has(status)) stopPolling();
  }

  function stopPolling() { pollGeneration += 1; if (pollTimer !== null) window.clearTimeout(pollTimer); pollTimer = null; }

  function startPolling(jobId, immediate = false) {
    stopPolling(); transientPollErrors = 0;
    const generation = pollGeneration;
    async function poll() {
      if (generation !== pollGeneration) return;
      try {
        const job = await requestJson(`${API.jobs}/${encodeURIComponent(jobId)}`); transientPollErrors = 0; showJob(jobId, job);
        if (!TERMINAL_STATES.has(job.status) && generation === pollGeneration) pollTimer = window.setTimeout(poll, POLL_INTERVAL_MS);
      } catch (error) {
        if (error.status === 404) { localStorage.removeItem(STORAGE_KEY); stopPolling(); resetWorkspace(); return; }
        transientPollErrors += 1;
        if (transientPollErrors <= MAX_TRANSIENT_POLL_ERRORS && generation === pollGeneration) { ui.jobMessage.textContent = "Conexão instável. Tentando novamente…"; pollTimer = window.setTimeout(poll, POLL_INTERVAL_MS); }
        else { ui.jobMessage.textContent = "Não foi possível atualizar o status. Recarregue para tentar novamente."; stopPolling(); }
      }
    }
    pollTimer = window.setTimeout(poll, immediate ? 0 : POLL_INTERVAL_MS);
  }

  function resetWorkspace() { stopPolling(); ui.workspace.hidden = true; ui.loading.hidden = true; ui.result.hidden = true; ui.jobPanel.hidden = true; }

  function renderSupportedSites() {
    const query = ui.sitesSearch.value.trim().toLocaleLowerCase("pt-BR");
    const visible = query
      ? supportedSites.filter((site) => `${site.name} ${site.extractor}`.toLocaleLowerCase("pt-BR").includes(query))
      : supportedSites;
    ui.sitesList.replaceChildren();
    visible.forEach((site) => {
      const item = el("li"), name = el("b", "", site.name), extractor = el("small", "", `Extractor: ${site.extractor}`);
      item.append(name, extractor); ui.sitesList.append(item);
    });
    if (!visible.length) ui.sitesList.append(el("li", "empty-site", query ? "Nenhum site corresponde ao filtro." : "Nenhum extractor público foi listado."));
    ui.sitesStatus.textContent = `${visible.length} de ${supportedSites.length} integrações exibidas.`;
  }

  async function loadSupportedSites() {
    if (sitesLoaded) return;
    sitesLoaded = true; ui.sitesStatus.textContent = "Carregando integrações da instalação atual…";
    try {
      const catalog = await requestJson(API.sites);
      supportedSites = Array.isArray(catalog.sites)
        ? catalog.sites.filter((site) => site && typeof site.name === "string" && typeof site.extractor === "string")
        : [];
      if (typeof catalog.warning === "string") ui.sitesWarning.textContent = catalog.warning;
      ui.sitesSearch.disabled = false; renderSupportedSites();
    } catch (_) {
      sitesLoaded = false;
      ui.sitesStatus.textContent = "Não foi possível carregar a lista agora. Feche e abra esta seção para tentar novamente.";
    }
  }

  function restoreJob() {
    let jobId = null;
    try { jobId = localStorage.getItem(STORAGE_KEY); } catch (_) { return; }
    if (!jobId) return;
    showJob(jobId, { status: "queued", progress: null, message: "Recuperando job salvo…" }); startPolling(jobId, true);
  }

  ui.form.addEventListener("submit", analyze);
  ui.newAnalysis.addEventListener("click", () => { resetWorkspace(); ui.url.focus(); });
  ui.dismissJob.addEventListener("click", () => { localStorage.removeItem(STORAGE_KEY); resetWorkspace(); ui.url.focus(); });
  ui.sitesDetails.addEventListener("toggle", () => { if (ui.sitesDetails.open) loadSupportedSites(); });
  ui.sitesSearch.addEventListener("input", renderSupportedSites);
  restoreJob();
})();

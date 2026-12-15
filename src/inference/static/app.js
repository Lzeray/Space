/* Local demo UI. All data is inserted with textContent (no innerHTML for data). */
const $ = (id) => document.getElementById(id);
let history = [];

function setText(id, value) {
  $(id).textContent = value == null ? "—" : String(value);
}

function showBanner(text, cls) {
  const b = $("banner");
  if (!text) { b.className = "banner hidden"; b.textContent = ""; return; }
  b.className = "banner " + (cls || "");
  b.textContent = text;
}

function renderTurn(turn, previous) {
  if (!turn) return;
  setText("mode-badge", turn.cloud_mode === "live" ? "живой облачный режим" : turn.cloud_mode === "gpu" ? "Qwen3 · GPU · живая генерация" :
    "ТЕСТОВЫЙ ТРАНСПОРТ (не облако)");
  $("mode-badge").className = "badge " + (turn.cloud_mode === "live" ? "live" : "");
  setText("p-question", turn.question || "");
  setText("p-status", turn.status + (turn.error_code ? " (" + turn.error_code + ")" : ""));
  setText("p-task", turn.task || "—");
  setText("p-program-name", turn.program_name || "—");
  setText("p-warnings", (turn.warnings || []).join("; ") || "—");
  $("journal-path").textContent = "Журнал: " + (turn.journal_path || "—") +
    (turn.turn_index ? " · ход " + turn.turn_index : "");

  const reqs = turn.outbound_requests || [];
  if (reqs.length) {
    const r = reqs[0];
    $("p-request-meta").textContent =
      (r.method || "") + " " + (r.url || "") + "\n" +
      "SHA-256: " + (r.body_sha256 || "") + " · байт: " + (r.body_bytes || 0) +
      "\nЗаголовки без секретов: " + JSON.stringify(r.headers || {});
    $("p-request-body").textContent = r.body || "";
    const cmp = $("p-request-cmp");
    if (previous && previous.outbound_requests && previous.outbound_requests.length) {
      const same = previous.outbound_requests[0].body_sha256 === r.body_sha256;
      cmp.textContent = same
        ? "Исходящее тело побайтно совпадает с предыдущим ходом (" + (previous.question || "предыдущий вопрос") + ")"
        : "Исходящее тело отличается от предыдущего хода";
      cmp.className = "cmp " + (same ? "same" : "diff");
    } else {
      cmp.textContent = "Первый ход в этой сессии";
      cmp.className = "cmp";
    }
  } else {
    $("p-request-meta").textContent = "Запроса к облаку не было (отправка заблокирована или недоступна).";
    $("p-request-body").textContent = "";
    $("p-request-cmp").textContent = "";
  }

  $("p-cloud-program").textContent = turn.program ? JSON.stringify(turn.program, null, 2) : "Программа отсутствует";
  $("p-audit").textContent = (turn.audit_notes || []).length
    ? (turn.audit_notes || []).join("; ")
    : "—";
  setText("p-relations", (turn.relations || []).join(", ") || "—");
  const used = (turn.used_fields || []).map((p) => Array.isArray(p) ? p.join(".") : String(p));
  setText("p-fields", used.join(", ") || "—");
  const ev = $("p-evidence");
  ev.textContent = "";
  (turn.evidence_quotes || []).forEach((q) => {
    const div = document.createElement("div");
    div.className = "ev";
    div.textContent = q.relation + ":" + q.evidence_id + " (источник " + q.source_id + ")\n«" + q.quote + "»";
    ev.appendChild(div);
  });
  if (!(turn.evidence_quotes || []).length) {
    const div = document.createElement("div");
    div.className = "small";
    div.textContent = "Нет текстовых свидетельств в этом ответе.";
    ev.appendChild(div);
  }

  setText("p-answer-text", turn.text || "—");
  $("p-answer-data").textContent = turn.data === null || turn.data === undefined
    ? "null" : JSON.stringify(turn.data, null, 2);

  if (turn.status === "cloud_unavailable") {
    showBanner("Облачная программа недоступна: новый ответ получить нельзя. Локальный решатель не подменяет облако.", "bad");
  } else if (turn.status === "blocked" || turn.status === "denied" || turn.status === "error") {
    showBanner("Ответ заблокирован: " + (turn.error_code || "") + " — " + (turn.message || ""), "bad");
  } else if (turn.status === "incomplete") {
    showBanner("Ответ показан частично: часть полей заблокирована проверкой свидетельств. " + (turn.warnings || []).join("; "), "");
  } else if (turn.status === "clarification" || turn.status === "unsupported") {
    showBanner(turn.text || turn.message || "Нужно уточнение.", "");
  } else {
    showBanner("Исходящий запрос неизменяем; ответ собран локально по проверенной программе облака.", "ok");
  }
}

function renderHistory() {
  const box = $("presets");
  // Presets are rendered separately; history is stored in a side list below footer if present.
  let histEl = document.getElementById("history-list");
  if (!histEl) {
    histEl = document.createElement("div");
    histEl.id = "history-list";
    histEl.className = "presets";
    histEl.style.padding = "0 22px 16px";
    document.body.insertBefore(histEl, document.querySelector("footer"));
  }
  histEl.textContent = "";
  const label = document.createElement("span");
  label.className = "small";
  label.textContent = "Ходы сессии:";
  histEl.appendChild(label);
  history.slice().reverse().forEach((turn) => {
    const btn = document.createElement("button");
    const idx = history.indexOf(turn);
    btn.textContent = "#" + turn.id + " " + (turn.status || "") + " · " +
      ((turn.outbound_requests && turn.outbound_requests[0] && turn.outbound_requests[0].body_sha256) || "—").slice(0, 8);
    btn.title = turn.question || "";
    btn.addEventListener("click", () => renderTurn(turn, history[idx - 1] || null));
    histEl.appendChild(btn);
  });
}

async function ask() {
  const question = $("question").value.trim();
  if (!question) return;
  showBanner("Выполняется opaque-цикл облака до разбора вопроса...", "");
  $("ask-btn").disabled = true;
  try {
    const res = await fetch("/api/ask", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({question, demo_swap: $("demo-swap").value || null}),
    });
    if (!res.ok) {
      showBanner("Ошибка локального интерфейса: " + res.status, "bad");
      return;
    }
    const turn = await res.json();
    history.push(turn);
    renderTurn(turn, history[history.length - 2] || null);
    renderHistory();
  } catch (e) {
    showBanner("Ошибка связи с локальным сервером: " + e, "bad");
  } finally {
    $("ask-btn").disabled = false;
  }
}

async function loadPresets() {
  const res = await fetch("/api/presets");
  const data = await res.json();
  const box = $("presets");
  box.textContent = "";
  data.presets.forEach((p) => {
    const btn = document.createElement("button");
    btn.textContent = p.label;
    btn.title = p.question;
    btn.addEventListener("click", () => { $("question").value = p.question; ask(); });
    box.appendChild(btn);
  });
}

async function loadHistory() {
  const res = await fetch("/api/history");
  const data = await res.json();
  history = data.turns || [];
  if (history.length) {
    renderTurn(history[history.length - 1], history[history.length - 2] || null);
    renderHistory();
  }
}

async function loadHealth() {
  try {
    const res = await fetch("/health");
    const h = await res.json();
    $("mode-badge").textContent = h.cloud_mode === "live" ? "живой облачный режим" : h.cloud_mode === "gpu" ? "Qwen3 · GPU · живая генерация" :
      "ТЕСТОВЫЙ ТРАНСПОРТ (не облако)";
    $("mode-badge").className = "badge " + (h.cloud_mode === "live" ? "live" : "");
    $("journal-path").textContent = "Журнал: " + h.journal_path + " · пакет " +
      h.package_id + " v" + h.package_version + " · профиль " + h.profile;
  } catch (e) { /* ignore */ }
}

$("ask-btn").addEventListener("click", ask);
$("question").addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === "Enter") ask();
});
loadHealth();
loadPresets();
loadHistory();

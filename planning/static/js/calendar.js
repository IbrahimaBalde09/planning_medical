(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function escapeHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function parseHHMM(hhmm) {
    if (!hhmm || typeof hhmm !== "string") return null;
    const m = hhmm.match(/^(\d{1,2}):(\d{2})$/);
    if (!m) return null;
    const h = Number(m[1]);
    const min = Number(m[2]);
    if (Number.isNaN(h) || Number.isNaN(min)) return null;
    return h * 60 + min;
  }

  function getMonthLabel(y, m) {
    const mois = [
      "Janvier", "Février", "Mars", "Avril", "Mai", "Juin",
      "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre"
    ];
    return `${mois[m - 1]} ${y}`;
  }

  function getNextMonth(y, m) {
    return m === 12 ? { y: y + 1, m: 1 } : { y, m: m + 1 };
  }

  function getPrevMonth(y, m) {
    return m === 1 ? { y: y - 1, m: 12 } : { y, m: m - 1 };
  }

  function formatDateFr(dateStr) {
    const d = new Date(`${dateStr}T00:00:00`);
    if (Number.isNaN(d.getTime())) return dateStr || "—";
    return d.toLocaleDateString("fr-FR", {
      weekday: "long",
      day: "numeric",
      month: "long",
      year: "numeric",
    });
  }

  function shortDateFr(dateStr) {
    const d = new Date(`${dateStr}T00:00:00`);
    if (Number.isNaN(d.getTime())) return dateStr || "—";
    return d.toLocaleDateString("fr-FR", {
      weekday: "short",
      day: "numeric",
      month: "short",
    });
  }

  function hashString(input) {
    const s = String(input ?? "");
    let hash = 0;
    for (let i = 0; i < s.length; i += 1) {
      hash = ((hash << 5) - hash) + s.charCodeAt(i);
      hash |= 0;
    }
    return Math.abs(hash);
  }

  function initialsFromName(fullName) {
    const parts = String(fullName || "").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "DR";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return `${parts[0][0] || ""}${parts[1][0] || ""}`.toUpperCase();
  }

  function doctorColor(ev) {
    const key = ev._doctorKey || ev._doctorLabel || "doctor";
    const hash = hashString(key);
    const palette = [
      "#c9daf8",
      "#d9ead3",
      "#fce5cd",
      "#ead1dc",
      "#d0e0e3",
      "#fff2cc",
      "#d9d2e9",
      "#cfe2f3",
      "#f4cccc",
      "#d5e8d4",
      "#e6d5ff",
      "#b6d7a8",
      "#cfe2f3",
      "#f9cb9c",
      "#d9b8f2",
      "#a2c4c9",
    ];
    return palette[hash % palette.length];
  }

  function specialtyTheme(spec) {
    const key = String(spec || "").toLowerCase();

    const map = [
      { test: ["cardio"], color: "#e11d48", label: "Cardiologie" },
      { test: ["pédia", "pedia"], color: "#2563eb", label: "Pédiatrie" },
      { test: ["trauma", "ortho"], color: "#f59e0b", label: "Traumatologie" },
      { test: ["psy"], color: "#16a34a", label: "Psychiatrie" },
      { test: ["toxico"], color: "#7c3aed", label: "Toxicologie" },
      { test: ["anesth", "réanim", "reanim"], color: "#0f766e", label: "Réanimation" },
      { test: ["radio"], color: "#0891b2", label: "Radiologie" },
      { test: ["chir"], color: "#ea580c", label: "Chirurgie" },
      { test: ["neuro"], color: "#4f46e5", label: "Neurologie" },
      { test: ["derma"], color: "#db2777", label: "Dermatologie" },
      { test: ["infect"], color: "#dc2626", label: "Infectiologie" },
      { test: ["urolog"], color: "#0284c7", label: "Urologie" },
      { test: ["gastro"], color: "#ca8a04", label: "Gastro" },
      { test: ["orl"], color: "#7c2d12", label: "ORL" },
    ];

    const found = map.find((row) => row.test.some((token) => key.includes(token)));
    return found || { color: "#334155", label: spec || "Spécialité" };
  }

  const MONTH_DAYS = Array.isArray(window.__MONTH_DAYS__) ? window.__MONTH_DAYS__ : [];
  const EVENTS_RAW = Array.isArray(window.__EVENTS__) ? window.__EVENTS__ : [];
  const CURRENT = window.__CURRENT__ || {};
  const IS_MANAGER = Boolean(window.__IS_MANAGER__);

  const gridEl = $("#calendarGrid");
  const prevLink = $("#prevLink");
  const nextLink = $("#nextLink");
  const monthLabelEl = $("#monthLabel");
  const searchInput = $("#searchInput");
  const fontRange = $("#fontRange");
  const autoGenerateBtn = $("#autoGenerateBtn");

  const modalBackdrop = $("#medicalModal");
  const modalClose = $("#modalClose");
  const modalSecondary = $("#modalSecondary");
  const modalPrimary = $("#modalPrimary");
  const modalTitle = $("#modalTitle");
  const modalSubtitle = $("#modalSubtitle");
  const modalDoctor = $("#modalDoctor");
  const modalSpeciality = $("#modalSpeciality");
  const modalPoste = $("#modalPoste");
  const modalTime = $("#modalTime");
  const modalStatus = $("#modalStatus");
  const modalAffectationId = $("#modalAffectationId");
  const modalComment = $("#modalComment");
  const modalSpecIcon = $("#modalSpecIcon");
  const modalBody = $(".modal-body");
  const modalActionsLeft = $("#modalActionsLeft");

  let searchTerm = "";
  let currentView = "month";
  let modalDefaultBodyHtml = "";
  let modalDefaultActionsLeftHtml = "";

  function setupMonthNav() {
    const y = Number(CURRENT.y);
    const m = Number(CURRENT.m);
    if (!Number.isFinite(y) || !Number.isFinite(m)) return;

    const prev = getPrevMonth(y, m);
    const next = getNextMonth(y, m);

    if (prevLink) prevLink.href = `?y=${prev.y}&m=${prev.m}`;
    if (nextLink) nextLink.href = `?y=${next.y}&m=${next.m}`;
    if (monthLabelEl) monthLabelEl.textContent = getMonthLabel(y, m);
  }

  function normalizeEvent(e) {
    const startMin = parseHHMM(e.heure_debut_effective);
    const endMin = parseHHMM(e.heure_fin_effective);
    const statusClass = (e.status_class || "").trim() || "status-default";
    const statut = (e.statut || "AUTO").trim().toUpperCase();
    const doctorLabel = `${(e.medecin_nom ?? "").trim()} ${(e.medecin_prenom ?? "").trim()}`.trim() || "Médecin";
    const specTheme = specialtyTheme(e.specialite || "");

    return {
      ...e,
      _startMin: startMin,
      _endMin: endMin,
      _doctorKey: String(e.medecin_id ?? `${e.medecin_nom ?? ""}_${e.medecin_prenom ?? ""}`),
      _doctorLabel: doctorLabel,
      _doctorInitials: initialsFromName(doctorLabel),
      _poste: (e.poste ?? "").trim(),
      _spec: (e.specialite ?? "").trim(),
      _statut: statut,
      _statusClass: statusClass,
      _specColor: specTheme.color,
      _specLabel: specTheme.label,
      _searchBlob: (
        `${e.medecin_nom ?? ""} ${e.medecin_prenom ?? ""} ${e.specialite ?? ""} ${e.poste ?? ""} ${statut}`
      ).toLowerCase(),
    };
  }

  const EVENTS = EVENTS_RAW.map(normalizeEvent);

  function filterEvents(events, term) {
    const q = String(term || "").trim().toLowerCase();
    if (!q) return events;
    return events.filter((ev) => ev._searchBlob.includes(q));
  }

  function groupByDate(events) {
    const map = new Map();
    for (const ev of events) {
      const d = ev.date;
      if (!d) continue;
      if (!map.has(d)) map.set(d, []);
      map.get(d).push(ev);
    }

    for (const [, arr] of map.entries()) {
      arr.sort(
        (a, b) =>
          (a._startMin ?? 9999) - (b._startMin ?? 9999) ||
          a._doctorLabel.localeCompare(b._doctorLabel)
      );
    }
    return map;
  }

  function resetModalToDefaultLayout() {
    if (modalBody) modalBody.innerHTML = modalDefaultBodyHtml;
    if (modalActionsLeft) modalActionsLeft.innerHTML = modalDefaultActionsLeftHtml;
  }

  function openModal() {
    if (!modalBackdrop) return;
    modalBackdrop.classList.add("open");
    modalBackdrop.setAttribute("aria-hidden", "false");
  }

  function closeModal() {
    if (!modalBackdrop) return;
    modalBackdrop.classList.remove("open");
    modalBackdrop.setAttribute("aria-hidden", "true");
  }

  function getEventTimeLabel(ev) {
    if (ev.heure_debut_effective && ev.heure_fin_effective) {
      return `${ev.heure_debut_effective} – ${ev.heure_fin_effective}`;
    }
    return "Horaire non défini";
  }

  function applyStatusClassToElement(el, ev) {
    if (!el) return;
    const classesToRemove = [
      "status-auto",
      "status-valide",
      "status-propose",
      "status-modifie",
      "status-replanifier",
      "status-annule",
      "status-default",
    ];
    el.classList.remove(...classesToRemove);
    el.classList.add(ev._statusClass || "status-default");
  }

  function paintCardWithDoctorColor(el, ev) {
    if (!el) return;
    el.style.background = doctorColor(ev);
  }

  function buildBadgeHtml(ev) {
    return `
      <span class="specialty-badge" style="color:${escapeHtml(ev._specColor)};">
        <span class="specialty-dot"></span>
        <span>${escapeHtml(ev._spec || "Spécialité")}</span>
      </span>
      <span class="status-badge ${escapeHtml(ev._statusClass || "status-default")}">
        ${escapeHtml(ev._statut || "AUTO")}
      </span>
    `;
  }

  function buildEventCardHtml(ev, compact = false) {
    const time = getEventTimeLabel(ev);
    return `
      <div class="event-card ${compact ? "compact" : ""}">
        <div class="event-card-top">
          <div class="event-user">
            <div class="event-avatar">${escapeHtml(ev._doctorInitials)}</div>
            <div class="event-user-text">
              <span class="event-doctor">Dr ${escapeHtml(ev._doctorLabel)}</span>
              <span class="event-poste">${escapeHtml(ev._poste || "Poste non défini")}</span>
            </div>
          </div>
          <div class="event-time">${escapeHtml(time)}</div>
        </div>
        <div class="event-meta">
          ${buildBadgeHtml(ev)}
        </div>
      </div>
    `;
  }

  function openModalFromEvent(ev, dateStr, timeLabel) {
    resetModalToDefaultLayout();

    const doctorEl = $("#modalDoctor");
    const specialityEl = $("#modalSpeciality");
    const posteEl = $("#modalPoste");
    const timeEl = $("#modalTime");
    const statusEl = $("#modalStatus");
    const affectationEl = $("#modalAffectationId");
    const commentEl = $("#modalComment");

    if (modalTitle) modalTitle.textContent = ev._poste || "Créneau";
    if (modalSubtitle) modalSubtitle.textContent = formatDateFr(dateStr);
    if (doctorEl) doctorEl.textContent = `Dr ${ev._doctorLabel || "—"}`;
    if (specialityEl) specialityEl.textContent = ev._spec || "—";
    if (posteEl) posteEl.textContent = ev._poste || "—";
    if (timeEl) timeEl.textContent = timeLabel || "Horaire non défini";

    if (statusEl) {
      statusEl.textContent = ev._statut || "AUTO";
      applyStatusClassToElement(statusEl, ev);
    }

    if (affectationEl) affectationEl.textContent = ev.id_affectation ?? "—";
    if (commentEl) commentEl.value = "";
    if (modalSpecIcon) modalSpecIcon.textContent = "🩺";

    openModal();
  }

  function openInfoModal(title, message) {
    resetModalToDefaultLayout();

    const doctorEl = $("#modalDoctor");
    const specialityEl = $("#modalSpeciality");
    const posteEl = $("#modalPoste");
    const timeEl = $("#modalTime");
    const statusEl = $("#modalStatus");
    const affectationEl = $("#modalAffectationId");
    const commentEl = $("#modalComment");

    if (modalTitle) modalTitle.textContent = title || "Information";
    if (modalSubtitle) modalSubtitle.textContent = "—";
    if (doctorEl) doctorEl.textContent = "—";
    if (specialityEl) specialityEl.textContent = "—";
    if (posteEl) posteEl.textContent = "—";
    if (timeEl) timeEl.textContent = message || "—";

    if (statusEl) {
      statusEl.textContent = "INFO";
      statusEl.className = "status-pill";
    }

    if (affectationEl) affectationEl.textContent = "—";
    if (commentEl) commentEl.value = "";
    if (modalSpecIcon) modalSpecIcon.textContent = "ℹ️";

    openModal();
  }

  function buildDayListModalHtml(dayEvents) {
    const rows = dayEvents.map((ev) => {
      const timeLabel = getEventTimeLabel(ev);
      return `
        <button
          type="button"
          class="day-list-item ${escapeHtml(ev._statusClass || "status-default")}"
          data-affectation-id="${escapeHtml(ev.id_affectation ?? "")}"
        >
          <div class="day-list-time">${escapeHtml(timeLabel)}</div>
          <div class="day-list-main">
            <div class="day-list-doctor">Dr ${escapeHtml(ev._doctorLabel)}</div>
            <div class="day-list-meta">
              ${buildBadgeHtml(ev)}
              <span class="schedule-chip">${escapeHtml(ev._poste || "Affectation")}</span>
            </div>
          </div>
        </button>
      `;
    }).join("");

    return `
      <div class="day-list-wrap">
        <div class="day-list-header">
          <div class="day-list-header-title">Toutes les affectations de la journée</div>
          <div class="day-list-header-subtitle">${dayEvents.length} affectation(s)</div>
        </div>
        <div class="day-list">
          ${rows || `<div class="day-list-empty">Aucune affectation.</div>`}
        </div>
      </div>
    `;
  }

  function openDayEventsModal(dateStr, dayEvents) {
    if (!modalBackdrop || !modalBody) return;

    resetModalToDefaultLayout();

    if (modalTitle) modalTitle.textContent = "Affectations du jour";
    if (modalSubtitle) modalSubtitle.textContent = formatDateFr(dateStr);
    if (modalSpecIcon) modalSpecIcon.textContent = "📅";

    modalBody.innerHTML = buildDayListModalHtml(dayEvents);

    const listButtons = modalBody.querySelectorAll(".day-list-item");
    listButtons.forEach((btn, index) => {
      const ev = dayEvents[index];
      if (ev) paintCardWithDoctorColor(btn, ev);

      btn.addEventListener("click", () => {
        const affectationId = btn.getAttribute("data-affectation-id");
        const selected = dayEvents.find((item) => String(item.id_affectation ?? "") === String(affectationId ?? ""));
        if (!selected) return;
        openModalFromEvent(selected, dateStr, getEventTimeLabel(selected));
      });
    });

    openModal();
  }

  function bindModal() {
    if (!modalBackdrop) return;

    if (modalBody) modalDefaultBodyHtml = modalBody.innerHTML;
    if (modalActionsLeft) modalDefaultActionsLeftHtml = modalActionsLeft.innerHTML;

    modalBackdrop.addEventListener("click", (e) => {
      if (e.target === modalBackdrop) closeModal();
    });

    if (modalClose) modalClose.addEventListener("click", closeModal);
    if (modalSecondary) modalSecondary.addEventListener("click", closeModal);
    if (modalPrimary) modalPrimary.addEventListener("click", closeModal);

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeModal();
    });
  }

  function buildMonthCell(day, dayEvents) {
    const cell = document.createElement("div");
    cell.className = "month-light-day";

    if (day.css && String(day.css).includes("muted")) cell.classList.add("is-other-month");
    if (day.is_today) cell.classList.add("is-today");

    const num = document.createElement("div");
    num.className = "month-light-num";
    num.textContent = day.day;

    const slots = document.createElement("div");
    slots.className = "month-light-slots";

    const maxVisible = 3;
    const visible = dayEvents.slice(0, maxVisible);

    visible.forEach((ev) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `month-light-pill ${ev._statusClass || "status-default"}`;
      paintCardWithDoctorColor(btn, ev);
      btn.innerHTML = buildEventCardHtml(ev);
      btn.addEventListener("click", () => {
        openModalFromEvent(ev, day.date, getEventTimeLabel(ev));
      });
      slots.appendChild(btn);
    });

    if (dayEvents.length > maxVisible) {
      const more = document.createElement("button");
      more.type = "button";
      more.className = "month-light-more";
      more.textContent = `+ ${dayEvents.length - maxVisible} autres`;
      more.addEventListener("click", () => {
        openDayEventsModal(day.date, dayEvents);
      });
      slots.appendChild(more);
    }

    cell.appendChild(num);
    cell.appendChild(slots);
    return cell;
  }

  function renderMonth(eventsByDate) {
    if (!gridEl) return;
    gridEl.className = "calendar-grid month-light";
    gridEl.innerHTML = "";

    for (const day of MONTH_DAYS) {
      const dayEvents = eventsByDate.get(day.date) || [];
      gridEl.appendChild(buildMonthCell(day, dayEvents));
    }
  }

  function chunkWeeks(days) {
    const chunks = [];
    for (let i = 0; i < days.length; i += 7) {
      chunks.push(days.slice(i, i + 7));
    }
    return chunks;
  }

  function buildWeekCard(ev, dateStr) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `week-card ${ev._statusClass || "status-default"}`;
    paintCardWithDoctorColor(btn, ev);
    btn.innerHTML = buildEventCardHtml(ev, true);
    btn.addEventListener("click", () => {
      openModalFromEvent(ev, dateStr, getEventTimeLabel(ev));
    });
    return btn;
  }

  function buildWeekSection(weekDays, eventsByDate, index) {
    const section = document.createElement("section");
    section.className = "week-section";

    const startDay = weekDays[0];
    const endDay = weekDays[weekDays.length - 1];

    const title = document.createElement("div");
    title.className = "week-section-title";
    title.textContent = `Semaine ${index + 1} • ${shortDateFr(startDay.date)} → ${shortDateFr(endDay.date)}`;

    const board = document.createElement("div");
    board.className = "week-board";

    weekDays.forEach((day) => {
      const col = document.createElement("div");
      col.className = "week-day-col";
      if (day.is_today) col.classList.add("is-today");
      if (day.css && String(day.css).includes("muted")) col.classList.add("is-other-month");

      const header = document.createElement("div");
      header.className = "week-day-header";
      header.innerHTML = `
        <div class="week-day-name">${escapeHtml(shortDateFr(day.date))}</div>
        <div class="week-day-count">${escapeHtml(String((eventsByDate.get(day.date) || []).length))} créneau(x)</div>
      `;

      const body = document.createElement("div");
      body.className = "week-day-body";

      const dayEvents = eventsByDate.get(day.date) || [];
      if (dayEvents.length === 0) {
        const empty = document.createElement("div");
        empty.className = "week-empty";
        empty.textContent = "Aucune affectation";
        body.appendChild(empty);
      } else {
        dayEvents.forEach((ev) => {
          body.appendChild(buildWeekCard(ev, day.date));
        });
      }

      col.appendChild(header);
      col.appendChild(body);
      board.appendChild(col);
    });

    section.appendChild(title);
    section.appendChild(board);
    return section;
  }

  function renderWeek(eventsByDate) {
    if (!gridEl) return;
    gridEl.className = "calendar-grid week-mode";
    gridEl.innerHTML = "";

    const weeks = chunkWeeks(MONTH_DAYS);
    weeks.forEach((weekDays, index) => {
      gridEl.appendChild(buildWeekSection(weekDays, eventsByDate, index));
    });
  }

  function updateActiveTab() {
    $$(".tab[data-view]").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.view === currentView);
    });
  }

  function render() {
    if (!gridEl) return;
    const eventsByDate = groupByDate(filterEvents(EVENTS, searchTerm));
    updateActiveTab();

    if (currentView === "week") {
      renderWeek(eventsByDate);
      return;
    }

    renderMonth(eventsByDate);
  }

  function bindSearch() {
    if (!searchInput) return;
    searchInput.addEventListener("input", () => {
      searchTerm = searchInput.value || "";
      render();
    });
  }

  function bindFontSize() {
    if (!fontRange) return;

    const apply = (v) => {
      if (gridEl) gridEl.style.fontSize = `${v}rem`;
    };

    apply(fontRange.value || 1);
    fontRange.addEventListener("input", () => apply(fontRange.value || 1));
  }

  function bindAutoGenerate() {
    if (!autoGenerateBtn) return;

    autoGenerateBtn.addEventListener("click", () => {
      if (!IS_MANAGER) {
        openInfoModal("Accès refusé", "Seuls les managers peuvent lancer l’auto-génération.");
        return;
      }

      const y = Number(CURRENT.y);
      const m = Number(CURRENT.m);
      window.location.href = `/auto-generer/?y=${encodeURIComponent(y)}&m=${encodeURIComponent(m)}`;
    });
  }

  function bindTabs() {
    $$(".tab[data-view]").forEach((tab) => {
      tab.addEventListener("click", () => {
        const view = tab.dataset.view;
        if (view !== "month" && view !== "week") {
          openInfoModal("Vue indisponible", "La vue année n’est pas encore activée.");
          return;
        }
        currentView = view;
        render();
      });
    });
  }

  function bindThemeRefresh() {
    document.addEventListener("medicalui:theme-changed", () => {
      render();
    });
  }

  function boot() {
    if (!gridEl) return;
    setupMonthNav();
    bindModal();
    bindSearch();
    bindFontSize();
    bindAutoGenerate();
    bindTabs();
    bindThemeRefresh();
    render();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
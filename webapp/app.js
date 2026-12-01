const tg = window.Telegram ? window.Telegram.WebApp : null;

const state = {
  user: null,
  moderatorUsername: "",
  courses: [],
  newsSub: null,
  activeCategory: "all",
  player: {
    courseId: null,
    courseTitle: "",
    slideNum: 1,
    totalSlides: 1,
    hasAccess: false,
    toc: [],
    zoom: 1,
    viewMode: "slide",
  },
};

function showToast(msg, duration = 3000) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), duration);
}

async function apiFetch(url, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {}),
  };
  if (tg && tg.initData) {
    headers["X-Telegram-Init-Data"] = tg.initData;
  }
  const res = await fetch(url, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || "Помилка сервера");
  }
  return data;
}

// === ИНИЦИАЛИЗАЦИЯ ===
async function initApp() {
  if (tg) {
    tg.ready();
    tg.expand();
  }
  installCopyProtection();
  bindNavigation();
  bindPlayerEvents();
  bindGiftAndStaffEvents();

  await loadBootstrap();
}

async function loadBootstrap() {
  try {
    const data = await apiFetch("/api/bootstrap");
    state.user = data.user;
    state.moderatorUsername = data.moderator_username;
    state.courses = data.courses;
    state.newsSub = data.news_subscription;

    document.getElementById("userIdLabel").textContent = `ID: ${data.user.id}`;
    document.getElementById("giftUserId").textContent = data.user.id;
    const dot = document.getElementById("userRoleDot");
    dot.className = `role-dot ${data.user.role}`;

    if (data.user.role === "admin" || data.user.role === "moderator") {
      document.getElementById("navStaffBtn").classList.remove("hidden");
    }

    renderCourses();
    renderNewsHeader();
  } catch (err) {
    showToast(err.message, 5000);
  }
}

// === ЗАЩИТА ОТ КОПИРОВАНИЯ И СКАЧИВАНИЯ ===
function installCopyProtection() {
  const blockIfProtected = (e) => {
    const playerOpen = !document.getElementById("playerOverlay").classList.contains("hidden");
    if (playerOpen || e.target.closest(".no-copy")) {
      e.preventDefault();
      return false;
    }
  };
  document.addEventListener("contextmenu", blockIfProtected);
  document.addEventListener("copy", blockIfProtected);
  document.addEventListener("cut", blockIfProtected);
  document.addEventListener("dragstart", blockIfProtected);

  document.addEventListener("keydown", (e) => {
    const playerOpen = !document.getElementById("playerOverlay").classList.contains("hidden");
    if (!playerOpen) return;

    if ((e.ctrlKey || e.metaKey) && ["c", "s", "p", "u", "a"].includes(e.key.toLowerCase())) {
      e.preventDefault();
      showToast("🔒 Копіювання та збереження курсу заборонено.");
      return;
    }
    if (e.key === "F12") {
      e.preventDefault();
      return;
    }
    if (e.key === "ArrowRight") changeSlide(1);
    if (e.key === "ArrowLeft") changeSlide(-1);
    if (e.key === "Escape") closePlayer();
  });
}

// === НАВИГАЦИЯ ПО ВКЛАДКАМ ===
function bindNavigation() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll("#categoryFilters .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      document.querySelectorAll("#categoryFilters .chip").forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      state.activeCategory = chip.dataset.cat;
      renderCourses();
    });
  });
}

function switchTab(tabName) {
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-view").forEach((sec) => {
    sec.classList.toggle("active", sec.id === `tab-${tabName}`);
  });
  if (tabName === "news") loadNewsFeed();
  if (tabName === "staff") loadStaffPanel();
}

// === КАТАЛОГ КУРСОВ ===
function renderCourses() {
  const container = document.getElementById("coursesList");
  const filtered = state.courses.filter(
    (c) => state.activeCategory === "all" || c.category === state.activeCategory
  );

  container.innerHTML = filtered
    .map((c) => {
      const isSoon = c.status === "coming_soon";
      const statusHtml = c.purchased
        ? `<span class="course-status">✅ Доступ відкрито</span>`
        : isSoon
        ? `<span class="course-status soon">⏳ Скоро</span>`
        : `<span class="course-status" style="color:var(--gold)">⭐️ ${c.price_stars} зірок</span>`;

      let actionsHtml = "";
      if (isSoon) {
        actionsHtml = `
          <button class="btn btn-secondary full-width" onclick="handleWaitlist('${c.id}')">
            ${c.in_waitlist ? "🔔 Ви у списку очікування" : "🔔 Повідомити про вихід"}
          </button>`;
      } else if (c.purchased) {
        const resumeTxt =
          c.progress_slide > 1 ? `Продовжити (слайд ${c.progress_slide})` : "Відкрити курс";
        actionsHtml = `
          <button class="btn btn-primary full-width" onclick="openCoursePlayer('${c.id}', '${escapeHtml(c.title)}', ${c.progress_slide})">
            ▶️ ${resumeTxt}
          </button>`;
      } else {
        actionsHtml = `
          <button class="btn btn-primary" style="flex:1" onclick="buyProduct('${c.id}')">
            ⭐️ Купити за ${c.price_stars}
          </button>
          <button class="btn btn-secondary" onclick="openCoursePlayer('${c.id}', '${escapeHtml(c.title)}', 1)">
            👀 Демо (${c.demo_slides} сл.)
          </button>
          <button class="btn btn-outline full-width" onclick="switchTab('gift')">
            🎁 Оплатити подарунком / Ввести спец-код
          </button>`;
      }

      return `
        <article class="course-card ${c.purchased ? "purchased" : ""}">
          <div>
            <div class="course-top">
              <span class="course-cat">${escapeHtml(c.category)}</span>
              ${statusHtml}
            </div>
            <h3 class="course-title">${escapeHtml(c.title)}</h3>
            <div class="course-subtitle">${escapeHtml(c.subtitle)}</div>
            <p class="course-desc">${escapeHtml(c.description)}</p>
          </div>
          <div class="course-actions">${actionsHtml}</div>
        </article>`;
    })
    .join("");
}

window.handleWaitlist = async (courseId) => {
  try {
    const res = await apiFetch("/api/waitlist", {
      method: "POST",
      body: JSON.stringify({ course_id: courseId }),
    });
    const c = state.courses.find((x) => x.id === courseId);
    if (c) c.in_waitlist = res.in_waitlist;
    renderCourses();
    showToast(res.in_waitlist ? "🔔 Додано до списку очікування!" : "Видалено зі списку очікування.");
  } catch (err) {
    showToast(err.message);
  }
};

window.buyProduct = async (productId) => {
  try {
    showToast("⏳ Створюю рахунок у Telegram Stars...");
    const res = await apiFetch("/api/invoice", {
      method: "POST",
      body: JSON.stringify({ product_id: productId }),
    });
    openStarsInvoice(res.invoice_url);
  } catch (err) {
    showToast(err.message, 4500);
  }
};

function openStarsInvoice(invoiceUrl) {
  if (tg && typeof tg.openInvoice === "function") {
    tg.openInvoice(invoiceUrl, async (status) => {
      if (status === "paid") {
        showToast("🎉 Оплата успішна! Оновлюю доступ...");
        await loadBootstrap();
      } else if (status === "cancelled") {
        showToast("Оплату скасовано.");
      } else if (status === "failed") {
        showToast("Помилка оплати. Спробуйте ще раз.");
      }
    });
  } else {
    window.open(invoiceUrl, "_blank");
  }
}

// === ПЛЕЕР ПРЕЗЕНТАЦИЙ (CANVAS + ВОДЯНОЙ ЗНАК) ===
function bindPlayerEvents() {
  document.getElementById("btnClosePlayer").addEventListener("click", closePlayer);
  document.getElementById("btnPrevSlide").addEventListener("click", () => changeSlide(-1));
  document.getElementById("btnNextSlide").addEventListener("click", () => changeSlide(1));

  const tocDrawer = document.getElementById("playerTocDrawer");
  document.getElementById("btnToggleToc").addEventListener("click", () => {
    tocDrawer.classList.toggle("open");
  });
  document.getElementById("btnCloseToc").addEventListener("click", () => {
    tocDrawer.classList.remove("open");
  });

  document.querySelectorAll(".mode-btn[data-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mode-btn[data-mode]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      applyViewMode(btn.dataset.mode);
    });
  });

  document.getElementById("btnZoomSlide").addEventListener("click", () => {
    const next = state.player.zoom === 1 ? 1.5 : state.player.zoom === 1.5 ? 2 : 1;
    state.player.zoom = next;
    document.getElementById("btnZoomSlide").textContent = `🔍 Зум: ${next}x`;
    const canvas = document.getElementById("slideCanvas");
    canvas.style.width = `${next * 100}%`;
  });

  // Свайпы на мобильном
  const wrap = document.getElementById("slideCanvasWrap");
  let touchStartX = 0;
  wrap.addEventListener("touchstart", (e) => {
    if (state.player.zoom === 1 && e.touches.length === 1) {
      touchStartX = e.touches[0].clientX;
    }
  });
  wrap.addEventListener("touchend", (e) => {
    if (state.player.zoom !== 1 || !touchStartX) return;
    const dx = e.changedTouches[0].clientX - touchStartX;
    touchStartX = 0;
    if (Math.abs(dx) > 55) {
      changeSlide(dx < 0 ? 1 : -1);
    }
  });
}

function applyViewMode(mode) {
  state.player.viewMode = mode;
  const slideWrap = document.getElementById("slideCanvasWrap");
  const textCard = document.getElementById("lessonTextCard");
  slideWrap.classList.toggle("hidden", mode === "text");
  textCard.classList.toggle("hidden", mode === "slide");
}

window.openCoursePlayer = async (courseId, title, startSlide = 1) => {
  try {
    const tocData = await apiFetch(`/api/course/${courseId}/toc`);
    state.player.courseId = courseId;
    state.player.courseTitle = title || tocData.title;
    state.player.totalSlides = tocData.total_slides;
    state.player.hasAccess = tocData.has_access;
    state.player.toc = tocData.toc;
    state.player.zoom = 1;
    document.getElementById("btnZoomSlide").textContent = "🔍 Зум: 1x";
    document.getElementById("slideCanvas").style.width = "100%";

    document.getElementById("playerCourseTitle").textContent = state.player.courseTitle;
    document.getElementById("playerOverlay").classList.remove("hidden");
    applyViewMode(state.player.viewMode);

    const initial = tocData.has_access ? Math.max(1, startSlide || tocData.last_slide_num) : 1;
    await loadSlide(initial);
  } catch (err) {
    showToast(err.message);
  }
};

function closePlayer() {
  document.getElementById("playerOverlay").classList.add("hidden");
  document.getElementById("playerTocDrawer").classList.remove("open");
  loadBootstrap();
}

function changeSlide(delta) {
  const next = state.player.slideNum + delta;
  if (next < 1 || next > state.player.totalSlides) return;
  loadSlide(next);
}

async function loadSlide(slideNum) {
  const cid = state.player.courseId;
  try {
    const data = await apiFetch(`/api/course/${cid}/slide/${slideNum}`);
    state.player.slideNum = slideNum;

    document.getElementById("playerSlideCounter").textContent = `Слайд ${slideNum} / ${data.total_slides}`;
    const pct = Math.round((slideNum / Math.max(1, data.total_slides)) * 100);
    document.getElementById("playerProgressFill").style.width = `${pct}%`;

    document.getElementById("demoBanner").classList.toggle("hidden", data.has_access);
    document.getElementById("lessonModuleTag").textContent = data.module || "";
    document.getElementById("lessonTitle").textContent = data.lesson_title || "";
    document.getElementById("lessonBody").textContent = data.lesson_content || "Конспект до цього слайду.";

    document.getElementById("btnPrevSlide").disabled = slideNum <= 1;
    document.getElementById("btnNextSlide").disabled = slideNum >= data.total_slides;

    renderToc(slideNum);
    drawProtectedCanvasSlide(data.image_data_url);
  } catch (err) {
    showToast(err.message, 4000);
  }
}

function renderToc(activeSlide) {
  const list = document.getElementById("playerTocList");
  list.innerHTML = state.player.toc
    .map((item) => {
      const cls = [
        "toc-item",
        item.slide_num === activeSlide ? "active" : "",
        item.locked ? "locked" : "",
      ].join(" ");
      const lockIcon = item.locked ? "🔒 " : "";
      return `
        <button class="${cls}" onclick="jumpToSlide(${item.slide_num}, ${item.locked})">
          ${lockIcon}<b>#${item.slide_num}</b> • ${escapeHtml(item.lesson_title)}
        </button>`;
    })
    .join("");
}

window.jumpToSlide = (num, locked) => {
  if (locked) {
    showToast("🔒 Придбайте курс, щоб відкрити цей слайд.");
    return;
  }
  document.getElementById("playerTocDrawer").classList.remove("open");
  loadSlide(num);
};

function drawProtectedCanvasSlide(dataUrl) {
  const canvas = document.getElementById("slideCanvas");
  const ctx = canvas.getContext("2d");
  const img = new Image();
  img.onload = () => {
    canvas.width = img.width;
    canvas.height = img.height;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(img, 0, 0);

    // Вшитая полупрозрачная сетка водяных знаков с ID и username покупателя
    const uname = state.user?.username ? `@${state.user.username}` : "StarCrypto";
    const watermark = `${uname} • ID: ${state.user?.id || ""}`;
    ctx.save();
    ctx.font = "bold 28px sans-serif";
    ctx.fillStyle = "rgba(255, 255, 255, 0.08)";
    ctx.translate(canvas.width / 2, canvas.height / 2);
    ctx.rotate(-0.35);
    for (let x = -canvas.width; x < canvas.width; x += 520) {
      for (let y = -canvas.height; y < canvas.height; y += 260) {
        ctx.fillText(watermark, x, y);
      }
    }
    ctx.restore();
  };
  img.src = dataUrl;
}

// === НОВОСТНОЙ РАДАР ===
function renderNewsHeader() {
  const sub = state.newsSub;
  const box = document.getElementById("newsSubBox");

  if (sub && sub.active) {
    box.innerHTML = `
      <div>
        <div style="color:var(--green);font-weight:700">✅ Підписка активна (залишилось ${sub.days_left} дн.)</div>
        <div class="label-sm">Розсилка щодня о 12:00 за Києвом</div>
      </div>
      <button class="btn btn-secondary btn-sm" onclick="buyProduct('sub_news_30d')">+ Продовжити (1000 ⭐️)</button>`;
  } else {
    box.innerHTML = `
      <div>
        <div style="font-weight:700">Підписка на 30 днів — 1000 ⭐️</div>
        <div class="label-sm">Автоматичні факти, теплова карта ринку та графіки о 12:00</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn btn-primary btn-sm" onclick="buyProduct('sub_news_30d')">⭐️ Оформити (1000 ⭐️)</button>
        <button class="btn btn-outline btn-sm" onclick="switchTab('gift')">🎁 Подарунком</button>
      </div>`;
  }
}

async function loadNewsFeed() {
  const feed = document.getElementById("newsFeed");
  feed.innerHTML = `<div class="card-panel muted">Завантаження стрічки...</div>`;
  try {
    const data = await apiFetch("/api/news");
    if (!data.digests || data.digests.length === 0) {
      feed.innerHTML = `<div class="card-panel muted">Перший випуск з'явиться сьогодні о 12:00 за Києвом.</div>`;
      return;
    }
    feed.innerHTML = data.digests
      .map(
        (d) => `
      <article class="news-card">
        <div class="news-card-head">
          <span class="news-date">${escapeHtml(d.title)}</span>
          <span class="news-sources">${escapeHtml(d.sources_used)}</span>
        </div>
        ${
          d.chart_data_url
            ? `<img src="${d.chart_data_url}" alt="Market Heatmap & Charts" style="width:100%;border-radius:12px;margin-bottom:12px;border:1px solid var(--border);" />`
            : ""
        }
        <pre class="news-pre">${escapeHtml(d.summary_text)}</pre>
      </article>`
      )
      .join("");
  } catch (err) {
    feed.innerHTML = `
      <div class="card-panel">
        <div style="font-weight:700;margin-bottom:6px;">🔒 Стрічка новин закрита</div>
        <p class="muted" style="margin:0;">
          Оформіть підписку вище (1000 ⭐️/міс), щоб щодня о 12:00 отримувати головні новини, теплову карту ринку та графіки цін.
        </p>
      </div>`;
  }
}

// === ПОДАРОК / СПЕЦ-КОД И ПАНЕЛЬ МОДЕРАТОРА ===
function bindGiftAndStaffEvents() {
  document.getElementById("btnCopyMyId").addEventListener("click", () => {
    if (!state.user) return;
    navigator.clipboard?.writeText(String(state.user.id));
    showToast(`📋 ID ${state.user.id} скопійовано!`);
  });

  document.getElementById("btnContactMod").addEventListener("click", () => {
    if (!state.moderatorUsername) {
      showToast("Юзернейм модератора ще не вказаний в налаштуваннях (.env).");
      return;
    }
    const url = `https://t.me/${state.moderatorUsername}`;
    if (tg && typeof tg.openTelegramLink === "function") {
      tg.openTelegramLink(url);
    } else {
      window.open(url, "_blank");
    }
  });

  document.getElementById("btnRedeemCode").addEventListener("click", async () => {
    const input = document.getElementById("promoCodeInput");
    const msgBox = document.getElementById("redeemResult");
    const code = input.value.trim();
    if (!code) return;

    msgBox.textContent = "⏳ Перевіряю код...";
    try {
      const res = await apiFetch("/api/redeem_code", {
        method: "POST",
        body: JSON.stringify({ code }),
      });
      if (res.status === "unlocked") {
        msgBox.style.color = "var(--green)";
        msgBox.textContent = `✅ ${res.message}`;
        input.value = "";
        await loadBootstrap();
      } else if (res.status === "invoice") {
        msgBox.style.color = "var(--gold)";
        msgBox.textContent = `⭐️ ${res.message}`;
        openStarsInvoice(res.invoice_url);
      }
    } catch (err) {
      msgBox.style.color = "var(--red)";
      msgBox.textContent = `⛔️ ${err.message}`;
    }
  });

  document.getElementById("btnCreateCode").addEventListener("click", async () => {
    const targetId = Number(document.getElementById("staffTargetId").value);
    const productId = document.getElementById("staffProduct").value;
    const price = Number(document.getElementById("staffPrice").value || 0);
    const note = document.getElementById("staffNote").value.trim();

    if (!targetId) {
      showToast("Вкажіть Telegram ID покупця!");
      return;
    }

    try {
      const res = await apiFetch("/api/staff/create_code", {
        method: "POST",
        body: JSON.stringify({
          target_user_id: targetId,
          product_id: productId,
          custom_price_stars: price,
          note,
        }),
      });
      const box = document.getElementById("staffCreatedBox");
      box.classList.remove("hidden");
      box.innerHTML = `
        <div>
          <div style="font-weight:700">🔑 ${res.code}</div>
          <div class="label-sm">Для ID: ${res.target_user_id} • Ціна: ${res.price_stars} ⭐️</div>
        </div>
        <button class="btn btn-secondary btn-sm" onclick="copyText('${res.code}')">📋 Копіювати</button>`;
      await loadStaffPanel();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("btnTriggerNews").addEventListener("click", async () => {
    try {
      showToast("⏳ Збираю новини та генерую графіки...");
      const res = await apiFetch("/api/admin/trigger_news", { method: "POST" });
      showToast(`✅ Розіслано ${res.sent_count} підписникам!`);
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("btnTestStar").addEventListener("click", async () => {
    try {
      showToast("⏳ Створюю тестовий рахунок на 1 ⭐️...");
      const res = await apiFetch("/api/admin/test_invoice", { method: "POST" });
      openStarsInvoice(res.invoice_url);
    } catch (err) {
      showToast(err.message, 4500);
    }
  });

  document.getElementById("btnRefundStar").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/refund_last", { method: "POST" });
      showToast(`💸 Повернено ${res.refunded_stars} ⭐️ на ваш баланс!`, 4000);
      await loadBootstrap();
    } catch (err) {
      showToast(err.message, 4000);
    }
  });

  document.getElementById("btnGrantSelf").addEventListener("click", async () => {
    try {
      await apiFetch("/api/admin/grant_all_self", { method: "POST" });
      showToast("👑 Вам відкрито всі курси та новини!");
      await loadBootstrap();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("btnResetSelf").addEventListener("click", async () => {
    try {
      await apiFetch("/api/admin/reset_my_purchases", { method: "POST" });
      showToast("🧹 Ваші покупки скинуто — тепер ви бачите все як звичайний покупець.");
      await loadBootstrap();
    } catch (err) {
      showToast(err.message);
    }
  });

  document.getElementById("btnBroadcastNews").addEventListener("click", async () => {
    const titleEl = document.getElementById("adminNewsTitle");
    const textEl = document.getElementById("adminNewsText");
    const saveEl = document.getElementById("adminNewsSaveFeed");
    const statusEl = document.getElementById("adminBroadcastStatus");

    const text = textEl.value.trim();
    if (!text) {
      showToast("Введіть текст новини для підписників!");
      return;
    }

    statusEl.style.color = "var(--muted)";
    statusEl.textContent = "⏳ Надсилаю сповіщення підписникам...";
    try {
      const res = await apiFetch("/api/admin/broadcast_news", {
        method: "POST",
        body: JSON.stringify({
          title: titleEl.value.trim() || "⚡️ Важлива новина",
          text,
          save_to_feed: saveEl.checked,
        }),
      });
      statusEl.style.color = "var(--green)";
      statusEl.textContent = `✅ Надіслано ${res.sent_count} з ${res.total_recipients} отримувачів (підписникам + адмінам)!`;
      textEl.value = "";
      showToast("📢 Повідомлення успішно розіслано!");
    } catch (err) {
      statusEl.style.color = "var(--red)";
      statusEl.textContent = `⛔️ ${err.message}`;
    }
  });
}

window.copyText = (txt) => {
  navigator.clipboard?.writeText(txt);
  showToast(`📋 Скопійовано: ${txt}`);
};

async function loadStaffPanel() {
  try {
    const data = await apiFetch("/api/staff/overview");
    const statsCard = document.getElementById("adminStatsCard");
    if (data.stats) {
      statsCard.classList.remove("hidden");
      document.getElementById("adminStatsGrid").innerHTML = `
        <div class="stat-box"><div class="stat-val">${data.stats.users_count}</div><div class="stat-lbl">Користувачів</div></div>
        <div class="stat-box"><div class="stat-val">${data.stats.total_stars_earned} ⭐️</div><div class="stat-lbl">Зібрано зірок</div></div>
        <div class="stat-box"><div class="stat-val">${data.stats.basic_buyers}</div><div class="stat-lbl">Базових курсів</div></div>
        <div class="stat-box"><div class="stat-val">${data.stats.pro_buyers}</div><div class="stat-lbl">PRO курсів</div></div>
        <div class="stat-box"><div class="stat-val">${data.stats.active_news_subs}</div><div class="stat-lbl">Підписок новини</div></div>
        <div class="stat-box"><div class="stat-val">${data.stats.unused_promo_codes}</div><div class="stat-lbl">Активних кодів</div></div>`;
    } else {
      statsCard.classList.add("hidden");
    }

    const listEl = document.getElementById("staffCodesList");
    listEl.innerHTML = data.recent_codes
      .map(
        (c) => `
      <div class="code-row">
        <div>
          <div><b>${c.code}</b> (${c.product_id})</div>
          <div class="label-sm">Для ID: ${c.target_user_id} • Ціна: ${c.custom_price_stars} ⭐️ ${c.note ? "• " + escapeHtml(c.note) : ""}</div>
        </div>
        <span style="color:${c.is_used ? "var(--muted)" : "var(--green)"};font-weight:700">
          ${c.is_used ? "Використано" : "Активний"}
        </span>
      </div>`
      )
      .join("");
  } catch (err) {
    showToast(err.message);
  }
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

initApp();

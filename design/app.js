/* =========================================================
   PickSpec — 화면 로직
   화면은 아래 6개 함수로만 그려져요:
     addMessage(role, text)        role: 'user' | 'ai'
     setLoading(isLoading)
     renderSpec(spec)
     renderMarket(stats)
     renderCards(cards)
     renderMore(items, remaining)
   서버를 붙일 때는 onSend(text) / onMore() 만 바꾸면 돼요.
   ========================================================= */

const CONFIG = {
  mockDelayMs: 3600,   // 가짜 응답 대기 시간 (서버 연결 후 삭제)
  loadingStepMs: 1100, // 로딩 단계 문구가 넘어가는 간격 (실서버는 7000~9000 권장)
};

/* ---------- DOM ---------- */
const $ = (id) => document.getElementById(id);
const el = {
  chatLog: $("chatLog"),
  chatIntro: $("chatIntro"),
  composer: $("composer"),
  input: $("chatInput"),
  sendBtn: $("sendBtn"),
  idle: $("idle"),
  skeleton: $("skeleton"),
  specPanel: $("specPanel"),
  spec: $("spec"),
  marketPanel: $("marketPanel"),
  market: $("market"),
  cardsSection: $("cardsSection"),
  cards: $("cards"),
  cardsCount: $("cardsCount"),
  empty: $("empty"),
  moreSection: $("moreSection"),
  moreList: $("moreList"),
  moreBtn: $("moreBtn"),
  moreBtnText: $("moreBtnText"),
  toast: $("toast"),
};

const state = {
  loading: false,
  lastStats: null,
  loadingNode: null,
  loadingTimer: null,
};

/* ---------- 아이콘 (직접 그린 SVG, 같은 선 굵기) ---------- */
const ICON = {
  met: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="currentColor" opacity=".16"/><path d="M7.5 12.3l3 3 6-6.3" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  unmet: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="currentColor" opacity=".16"/><path d="M8.5 8.5l7 7M15.5 8.5l-7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>',
  unknown: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9" fill="currentColor" opacity=".16"/><path d="M9.6 9.4a2.5 2.5 0 014.8 1c0 1.7-2.4 2-2.4 3.6" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/><circle cx="12" cy="17" r="1.25" fill="currentColor"/></svg>',
  caution: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4l9 16H3l9-16z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M12 10v4" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="17" r="1.1" fill="currentColor"/></svg>',
  copy: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M16 8V6.5A2.5 2.5 0 0013.5 4h-7A2.5 2.5 0 004 6.5v7A2.5 2.5 0 006.5 16H8" fill="none" stroke="currentColor" stroke-width="2"/></svg>',
  done: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  external: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 5h5v5M19 5l-8 8" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/><path d="M18 14v4a2 2 0 01-2 2H6a2 2 0 01-2-2V8a2 2 0 012-2h4" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
  photo: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="9" cy="10" r="1.8" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M4 17l5-4.5 4 3.5 3-2.5 4 3.5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>',
  ai: '<svg viewBox="0 0 64 64" aria-hidden="true"><rect width="64" height="64" rx="6" fill="#FFD400"/><path d="M20 21v-2c0-7 24-7 24 0v2" fill="none" stroke="#222222" stroke-width="3.5"/><path d="M14 20h36l5 38H9z" fill="#222222"/><rect x="14" y="25" width="36" height="1.6" fill="#FFD400"/><rect x="19" y="30" width="5" height="8" fill="#FFD400"/><rect x="28" y="30" width="5" height="8" fill="#FFD400"/><path d="M15 37h22v5a11 11 0 0 1-22 0z" fill="#FFD400"/><rect x="23.5" y="51" width="5" height="5" fill="#FFD400"/><circle cx="48.5" cy="48.5" r="12" fill="#00A040" stroke="#FFD400" stroke-width="3"/><path d="M42.5 48.5l4.5 4.5 8-8.5" fill="none" stroke="#FFFFFF" stroke-width="3.5"/></svg>',
};

const STATUS_TEXT = { met: "충족", unmet: "불충족", unknown: "확인 불가" };

/* ---------- 작은 도우미 ---------- */
function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

/** 128000 → "12만 8,000원", 150000 → "15만 원" */
function formatWon(n) {
  if (typeof n !== "number" || !isFinite(n)) return escapeHtml(n);
  const man = Math.floor(n / 10000);
  const rest = n % 10000;
  if (man === 0) return `${rest.toLocaleString("ko-KR")}원`;
  if (rest === 0) return `${man.toLocaleString("ko-KR")}만 원`;
  return `${man.toLocaleString("ko-KR")}만 ${rest.toLocaleString("ko-KR")}원`;
}

/** 간단한 마크다운: 문단, **굵게**, 번호 목록(적힌 번호 그대로), 번호 아래 점 목록은 그 번호 안에 들여쓰기, ### 제목, [글](링크), --- 구분선 */
function miniMarkdown(text) {
  const lines = escapeHtml(text).split(/\r?\n/);
  let html = "";
  let list = null;      // "ul" | "ol"
  let inSub = false;    // 번호 항목 안의 점 목록
  let liOpen = false;   // 번호 항목 <li>가 열려 있는지
  let para = [];
  const flushPara = () => { if (para.length) { html += `<p>${para.join("<br>")}</p>`; para = []; } };
  const closeSub = () => { if (inSub) { html += "</ul>"; inSub = false; } };
  const closeLi = () => { closeSub(); if (liOpen) { html += "</li>"; liOpen = false; } };
  const closeList = () => { closeLi(); if (list) { html += `</${list}>`; list = null; } };
  for (const raw of lines) {
    const line = raw.trimEnd();
    const num = line.match(/^\s*(\d+)[.)]\s+(.*)$/);
    const bullet = line.match(/^\s*[-•*]\s+(.*)$/);
    const head = line.match(/^\s*#{1,6}\s+(.*)$/);
    if (num) {
      flushPara();
      if (list !== "ol") { closeList(); html += "<ol>"; list = "ol"; }
      closeLi();
      html += `<li value="${num[1]}">${num[2]}`; liOpen = true;   // 적힌 번호를 그대로 쓴다
      continue;
    }
    if (bullet) {
      flushPara();
      if (list === "ol" && liOpen) {             // 번호 항목 아래의 보기 → 그 번호 안에 들여쓰기
        if (!inSub) { html += "<ul>"; inSub = true; }
        html += `<li>${bullet[1]}</li>`;
        continue;
      }
      if (list !== "ul") { closeList(); html += "<ul>"; list = "ul"; }
      html += `<li>${bullet[1]}</li>`;
      continue;
    }
    if (line.trim() === "") { flushPara(); continue; }   // 빈 줄은 목록을 끊지 않는다
    // 번호 항목 바로 뒤의 설명 줄(예: "(모르시면 …)")은 그 번호에 붙인다 → 번호가 끊기지 않게
    if (list === "ol" && liOpen && !inSub && (/^\s+/.test(raw) || /^\s*[(（]/.test(line))) {
      html += `<br><span class="md-sub">${line.trim()}</span>`;
      continue;
    }
    closeList();
    if (/^\s*-{3,}\s*$/.test(line)) { html += "<hr>"; continue; }
    if (head) { flushPara(); html += `<p class="md-h">${head[1]}</p>`; continue; }
    para.push(line);
  }
  flushPara();
  closeList();
  return html
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
}

function scrollChatToEnd() {
  el.chatLog.scrollTop = el.chatLog.scrollHeight;
}

function thumbHtml(src, alt) {
  const fallback = `<div class="thumb-fallback" role="img" aria-label="사진 없음">${ICON.photo}</div>`;
  if (!src) return `<div class="thumb">${fallback}</div>`;
  return `<div class="thumb"><img src="${escapeHtml(src)}" alt="${escapeHtml(alt)}" loading="lazy"></div>`;
}

// 사진을 못 불러오면 '사진 없음' 칸으로 바꿔요
document.addEventListener("error", (e) => {
  const img = e.target;
  if (img.tagName === "IMG" && img.parentElement?.classList.contains("thumb")) {
    img.parentElement.innerHTML = `<div class="thumb-fallback" role="img" aria-label="사진 없음">${ICON.photo}</div>`;
  }
}, true);

function showToast(msg) {
  el.toast.textContent = msg;
  el.toast.classList.add("is-on");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.toast.classList.remove("is-on"), 1600);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  }
}

/* =========================================================
   화면 함수 (계약)
   ========================================================= */

/** 채팅 말풍선 추가 */
function addMessage(role, text) {
  el.chatIntro.hidden = true;
  const wrap = document.createElement("div");
  wrap.className = `msg msg-${role === "user" ? "user" : "ai"}`;
  if (role === "user") {
    wrap.innerHTML = `<div class="bubble">${escapeHtml(text).replace(/\n/g, "<br>")}</div>`;
  } else {
    wrap.innerHTML = `<div class="msg-who">${ICON.ai}픽스펙</div><div class="bubble">${miniMarkdown(text)}</div>`;
  }
  // 로딩 말풍선이 있으면 그 앞에 넣어요
  if (state.loadingNode && state.loadingNode.isConnected) {
    el.chatLog.insertBefore(wrap, state.loadingNode);
  } else {
    el.chatLog.appendChild(wrap);
  }
  scrollChatToEnd();
  return wrap;
}

/** 로딩 표시 켜기/끄기 */
function setLoading(isLoading) {
  state.loading = !!isLoading;
  el.input.disabled = state.loading;
  updateSendState();
  document.querySelectorAll(".example-btn, .tip-btn").forEach((b) => (b.disabled = state.loading));

  clearInterval(state.loadingTimer);

  if (state.loading) {
    // 결과판: 이전 결과를 가리고 스켈레톤
    el.idle.hidden = true;
    el.empty.hidden = true;
    el.specPanel.hidden = true;
    el.marketPanel.hidden = true;
    el.cardsSection.hidden = true;
    el.moreSection.hidden = true;
    el.skeleton.hidden = false;

    // 채팅: 로딩 말풍선
    const steps = ["조건 정리", "번개장터 매물 검색", "사양 확인", "추천 이유 정리"];
    const node = document.createElement("div");
    node.className = "msg msg-ai";
    node.setAttribute("aria-busy", "true");
    node.innerHTML = `
      <div class="msg-who">${ICON.ai}픽스펙</div>
      <div class="bubble loading-bubble">
        <div class="loading-head">매물을 찾고 있어요 <span class="dots" aria-hidden="true"><i></i><i></i><i></i></span></div>
        <div class="loading-sub">보통 20~40초 걸려요</div>
        <ol class="loading-steps">${steps.map((s, i) => `<li class="${i === 0 ? "is-active" : ""}">${s}</li>`).join("")}</ol>
      </div>`;
    el.chatLog.appendChild(node);
    state.loadingNode = node;
    scrollChatToEnd();

    let i = 0;
    const items = node.querySelectorAll(".loading-steps li");
    state.loadingTimer = setInterval(() => {
      if (i >= items.length - 1) return clearInterval(state.loadingTimer);
      items[i].className = "is-done";
      i += 1;
      items[i].className = "is-active";
    }, CONFIG.loadingStepMs);
  } else {
    el.skeleton.hidden = true;
    if (state.loadingNode) state.loadingNode.remove();
    state.loadingNode = null;
    el.input.focus({ preventScroll: true });
  }
}

/** 1. 주문서 요약 */
function renderSpec(spec) {
  if (!spec) { el.specPanel.hidden = true; return; }
  el.idle.hidden = true;
  const chip = (c, kind) => `
    <span class="chip ${kind === "must" ? "chip-must" : ""} ${c.estimated ? "is-estimated" : ""}">
      ${escapeHtml(c.label)}${c.value ? ` <b>${escapeHtml(c.value)}</b>` : ""}
      ${c.estimated ? '<span class="chip-est" title="말씀하신 내용으로 추정한 조건이에요">추정</span>' : ""}
    </span>`;
  const budget = typeof spec.budget === "number" ? `${formatWon(spec.budget)} 이하` : escapeHtml(spec.budget || "정하지 않음");
  const must = spec.must?.length ? spec.must.map((c) => chip(c, "must")).join("") : '<span class="chip">없음</span>';
  const nice = spec.nice?.length ? spec.nice.map((c) => chip(c, "nice")).join("") : '<span class="chip">없음</span>';
  const hasEstimate = [...(spec.must || []), ...(spec.nice || [])].some((c) => c.estimated);

  el.spec.innerHTML = `
    <dl class="spec-grid">
      <dt>품목</dt><dd class="spec-value">${escapeHtml(spec.category)}</dd>
      <dt>예산</dt><dd class="spec-value num">${budget}</dd>
      <dt>꼭 필요한 조건</dt><dd><div class="chips">${must}</div></dd>
      <dt>있으면 좋은 조건</dt><dd><div class="chips">${nice}</div></dd>
    </dl>
    ${hasEstimate ? '<p class="spec-foot"><span class="chip-est">추정</span> 표시는 말씀하신 상황을 보고 제가 짐작한 조건이에요.</p>' : ""}`;
  el.specPanel.hidden = false;
}

/** 2. 시세 안내 — null이면 숨김 */
function renderMarket(stats) {
  state.lastStats = stats || null;
  if (!stats) { el.marketPanel.hidden = true; return; }
  const { count, p25, median, p75 } = stats;
  // 막대 범위: 사분위 바깥으로 약간 여유
  const span = Math.max(p75 - p25, 1);
  const lo = Math.max(0, p25 - span * 0.8);
  const hi = p75 + span * 0.8;
  const pos = (v) => `${(((v - lo) / (hi - lo)) * 100).toFixed(2)}%`;

  el.market.innerHTML = `
    <p class="market-text">지금 올라온 매물 <strong class="num">${count.toLocaleString("ko-KR")}개</strong> 중 절반이
      <strong class="num">${formatWon(p25)}~${formatWon(p75)}</strong>, 가운데 가격은 <strong class="num">${formatWon(median)}</strong>이에요.</p>
    <div class="range" role="img" aria-label="매물 절반이 ${formatWon(p25)}에서 ${formatWon(p75)} 사이, 가운데 가격 ${formatWon(median)}">
      <span class="range-label is-top num" style="left:${pos(median)}">가운데 ${formatWon(median)}</span>
      <div class="range-track">
        <div class="range-band" style="left:${pos(p25)};width:calc(${pos(p75)} - ${pos(p25)})"></div>
        <div class="range-median" style="left:${pos(median)}"></div>
      </div>
      <span class="range-label is-bottom num" style="left:${pos(p25)}">${formatWon(p25)}</span>
      <span class="range-label is-bottom num" style="left:${pos(p75)}">${formatWon(p75)}</span>
    </div>`;
  el.marketPanel.hidden = false;
}

function priceCompareHtml(price) {
  const s = state.lastStats;
  if (!s || typeof price !== "number") return "";
  const diff = price - s.median;
  if (Math.abs(diff) < 5000) return '<span class="price-cmp">시세 수준</span>';
  return diff < 0
    ? `<span class="price-cmp is-low">시세보다 ${formatWon(-diff)} 저렴</span>`
    : `<span class="price-cmp is-high">시세보다 ${formatWon(diff)} 높음</span>`;
}

function checkSummary(checks = []) {
  const n = { met: 0, unmet: 0, unknown: 0 };
  checks.forEach((c) => (n[c.status] = (n[c.status] || 0) + 1));
  const parts = [];
  if (n.met) parts.push(`충족 <b>${n.met}</b>`);
  if (n.unmet) parts.push(`불충족 <b>${n.unmet}</b>`);
  if (n.unknown) parts.push(`확인 불가 <b>${n.unknown}</b>`);
  return `조건 ${checks.length}개 중 ${parts.join(" · ")}`;
}

/** 추천 카드 한 장 (상단 3개와 '더 보기' 상세 카드가 함께 씀) */
function cardHtml(c, idx) {
    const checks = (c.checks || []).map((k) => {
      const st = STATUS_TEXT[k.status] ? k.status : "unknown";
      return `
        <li class="check">
          <span class="status status-${st}">${ICON[st]}${STATUS_TEXT[st]}</span>
          <div><span class="check-label">${escapeHtml(k.label)}</span>${k.note ? `<span class="check-note">${escapeHtml(k.note)}</span>` : ""}</div>
        </li>`;
    }).join("");

    const questions = (c.questions || []).map((q) => `
      <li class="question">
        <p>${escapeHtml(q)}</p>
        <button type="button" class="copy-btn" data-copy="${escapeHtml(q)}" aria-label="질문 복사: ${escapeHtml(q)}">${ICON.copy}<span>복사</span></button>
      </li>`).join("");

    return `
      <article class="card" aria-labelledby="card-title-${idx}">
        <div class="card-head">
          ${thumbHtml(c.image, c.title)}
          <div class="card-meta">
            <div class="card-rank">${c.badge ? `<span class="badge ${idx === 0 ? "" : "is-soft"}">${escapeHtml(c.badge)}</span>` : ""}</div>
            <h3 class="card-title" id="card-title-${idx}">${escapeHtml(c.title)}</h3>
            <div class="price-row"><span class="price">${typeof c.price === "number" ? formatWon(c.price) : escapeHtml(c.price)}</span>${priceCompareHtml(c.price)}</div>
            ${c.checks?.length ? `<span class="check-summary">${checkSummary(c.checks)}</span>` : ""}
          </div>
        </div>
        ${checks ? `<p class="checks-title">조건별 확인</p><ul class="checks">${checks}</ul>` : ""}
        <div class="card-body">
          ${c.caution ? `<div class="caution">${ICON.caution}<div><strong>주의할 점</strong> ${escapeHtml(c.caution)}</div></div>` : ""}
          ${questions ? `<div><p class="questions-title">판매자에게 물어보세요</p><ul class="questions">${questions}</ul></div>` : ""}
          ${c.url ? `<div class="card-actions"><a class="go-btn" href="${escapeHtml(c.url)}" target="_blank" rel="noopener noreferrer">매물 보러 가기 ${ICON.external}</a></div>` : ""}
        </div>
      </article>`;
}

/** 3. 추천 카드 (최대 3개). 빈 배열이면 '결과 없음' */
function renderCards(cards) {
  const list = Array.isArray(cards) ? cards.slice(0, 5) : [];
  el.idle.hidden = true;
  if (!list.length) {
    el.cardsSection.hidden = true;
    el.moreSection.hidden = true;
    el.empty.hidden = false;
    return;
  }
  el.empty.hidden = true;
  el.cardsCount.textContent = `근거가 확실한 순서로 ${list.length}개`;

  el.cards.innerHTML = list.map((c, idx) => cardHtml(c, idx)).join("");

  el.cardsSection.hidden = false;
  el.moreList.innerHTML = "";
}

/** 4. 더 보기 목록. items는 카드와 같은 모양, remaining은 남은 개수 */
function renderMore(items, remaining) {
  (items || []).forEach((it) => {
    if (it.checks && it.checks.length) {
      const li = document.createElement("li");
      li.className = "more-card";
      li.innerHTML = cardHtml(it, `m${el.moreList.children.length}`);
      el.moreList.appendChild(li);
      return;
    }
    const reason = it.reason || (it.checks?.length ? checkSummary(it.checks).replace(/<\/?b>/g, "") : "");
    const li = document.createElement("li");
    const tag = it.url ? "a" : "div";
    li.innerHTML = `
      <${tag} class="more-item" ${it.url ? `href="${escapeHtml(it.url)}" target="_blank" rel="noopener noreferrer"` : ""}>
        ${thumbHtml(it.image, it.title)}
        <div class="more-info">
          <div class="more-top">${it.badge ? `<span class="badge is-soft">${escapeHtml(it.badge)}</span>` : ""}<span class="more-title">${escapeHtml(it.title)}</span></div>
          ${reason ? `<span class="more-reason">${escapeHtml(reason)}</span>` : ""}
        </div>
        <span class="more-price">${typeof it.price === "number" ? formatWon(it.price) : escapeHtml(it.price)}</span>
      </${tag}>`;
    el.moreList.appendChild(li);
  });

  const left = Math.max(0, Number(remaining) || 0);
  el.moreBtn.disabled = false;
  el.moreBtn.hidden = left === 0;
  el.moreBtnText.textContent = `조건에 맞는 매물 ${left}개 더 보기`;
  el.moreSection.hidden = left === 0 && !el.moreList.children.length;
}

/* =========================================================
   가짜 데이터 (청소기 예시: 예산 15만 원, 고양이, 무선)
   서버 연결 후 이 블록과 onSend/onMore 안의 mock 부분을 지우면 돼요.
   ========================================================= */
/** 예시용 청소기 그림 (실제 매물 사진 대신). 서버 연결 후 삭제 */
function mockImage(body, accent, kind = "stick") {
  const stick = `
    <rect x="96" y="22" width="10" height="112" rx="5" fill="#c9d3d0"/>
    <rect x="94" y="14" width="14" height="16" rx="4" fill="${body}"/>
    <rect x="78" y="112" width="46" height="44" rx="12" fill="${body}"/>
    <rect x="86" y="120" width="20" height="28" rx="6" fill="${accent}" opacity=".6"/>
    <path d="M124 124h8a6 6 0 0 1 6 6v10" stroke="${body}" stroke-width="7" fill="none" stroke-linecap="round"/>
    <rect x="66" y="160" width="70" height="16" rx="8" fill="${body}"/>
    <rect x="70" y="171" width="62" height="6" rx="3" fill="${accent}"/>`;
  const handy = `
    <rect x="40" y="86" width="98" height="42" rx="16" fill="${body}"/>
    <rect x="48" y="94" width="32" height="26" rx="8" fill="${accent}" opacity=".6"/>
    <path d="M138 96l28-7v36l-28-7z" fill="${body}"/>
    <path d="M100 86c0-22 28-22 28 0" stroke="${body}" stroke-width="8" fill="none"/>`;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200"><rect width="200" height="200" fill="#eef3f1"/><ellipse cx="100" cy="182" rx="58" ry="6" fill="#d5dedb"/>${kind === "handy" ? handy : stick}</svg>`;
  return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
}

const MOCK_URL = "https://m.bunjang.co.kr/search/products?q=" + encodeURIComponent("무선청소기");

const MOCK = {
  reply:
    "**무선 청소기**를 찾아봤어요. 예산 15만 원 안에서, 고양이 털을 잘 빨아들이는 제품 위주로 골랐어요.\n\n" +
    "- 지금 올라온 매물 **38개** 중 조건에 맞는 건 **8개**\n" +
    "- 그중 근거가 가장 확실한 **3개**를 오른쪽에 정리했어요\n\n" +
    "소음은 공식 수치가 없는 제품이 많아서 **확인 불가**로 표시했어요.",
  spec: {
    category: "무선 청소기",
    budget: 150000,
    must: [
      { label: "무선", value: "충전식", estimated: false },
      { label: "반려동물 털", value: "털 엉킴 방지 브러시", estimated: true },
    ],
    nice: [
      { label: "소음", value: "조용한 편", estimated: true },
      { label: "무게", value: "2kg 안팎", estimated: false },
      { label: "먼지통", value: "물세척 가능", estimated: true },
    ],
  },
  market: { count: 38, p25: 85000, median: 112000, p75: 135000 },
  cards: [
    {
      title: "무선 스틱청소기 펫 브러시 포함 · 2023년 구매, 배터리 분리형",
      price: 128000,
      image: mockImage("#3c4b48", "#2f8f78"),
      url: MOCK_URL,
      badge: "종합 추천",
      checks: [
        { label: "무선 (충전식)", status: "met", note: "분리형 배터리, 최대 약 40분 사용 (공식 스펙)" },
        { label: "반려동물 털", status: "met", note: "털 엉킴 방지 브러시가 기본 구성품이에요" },
        { label: "예산 15만 원 이하", status: "met", note: "12만 8,000원" },
        { label: "소음", status: "unknown", note: "제조사가 소음 수치를 공개하지 않았어요" },
      ],
      caution: "구매한 지 1년이 넘어서, 배터리 실사용 시간이 공식 수치보다 짧을 수 있어요.",
      questions: [
        "한 번 충전하면 실제로 몇 분 정도 쓰셨나요?",
        "펫 브러시에 털 엉킴이 있었나요? 브러시 사진 한 장 부탁드려요.",
        "직거래 가능한 지역이 어디인가요?",
      ],
    },
    {
      title: "가벼운 무선청소기 1.4kg 자취용 · 거치대 포함",
      price: 89000,
      image: mockImage("#c9d2cf", "#5b7cc4"),
      url: MOCK_URL,
      badge: "가성비",
      checks: [
        { label: "무선 (충전식)", status: "met", note: "최대 약 30분 사용 (공식 스펙)" },
        { label: "반려동물 털", status: "unknown", note: "헤드 구성품 사진이 없어 확인할 수 없어요" },
        { label: "예산 15만 원 이하", status: "met", note: "8만 9,000원 · 시세보다 저렴" },
        { label: "무게 2kg 안팎", status: "met", note: "본체 1.4kg (공식 스펙)" },
      ],
      caution: "판매글에 ‘흡입력이 조금 약해졌다’고 적혀 있어요. 필터 교체 여부를 꼭 확인하세요.",
      questions: [
        "필터는 언제 마지막으로 교체하셨나요?",
        "바닥 브러시 말고 다른 헤드도 같이 주시나요?",
      ],
    },
    {
      title: "무선청소기 미개봉급 · 번개페이 안전결제 가능, 택배비 포함",
      price: 139000,
      image: mockImage("#7d3f52", "#e0a33a"),
      url: MOCK_URL,
      badge: "거래 편의",
      checks: [
        { label: "무선 (충전식)", status: "met", note: "최대 약 45분 사용 (공식 스펙)" },
        { label: "반려동물 털", status: "met", note: "펫 전용 미니 브러시 포함" },
        { label: "예산 15만 원 이하", status: "met", note: "13만 9,000원 · 택배비 포함" },
        { label: "먼지통 물세척", status: "unmet", note: "먼지통이 분리되지 않는 모델이에요 (공식 스펙)" },
      ],
      caution: "택배거래만 가능해요. 계좌이체 말고 안전결제로 거래하세요.",
      questions: [
        "박스와 구성품이 모두 있나요? 사진으로 보여주실 수 있나요?",
        "안전결제로 구매해도 될까요?",
      ],
    },
  ],
  more: [
    { title: "핸디형 겸용 무선청소기 · 고양이 털 청소용으로 사용", price: 75000, image: mockImage("#56606b", "#c06a4a", "handy"), url: MOCK_URL, badge: "가성비", reason: "털 전용 브러시 포함, 다만 사용 시간 약 20분으로 짧아요" },
    { title: "무선 스틱청소기 · 배터리 새로 교체함", price: 118000, image: mockImage("#2c3a52", "#7fb7a6"), url: MOCK_URL, badge: "종합 추천", reason: "배터리 교체 영수증 있음, 펫 브러시는 확인 불가" },
    { title: "저소음 무선청소기 · 원룸 사용, 상태 깨끗", price: 99000, image: mockImage("#b8c0bd", "#9a7bd0"), url: MOCK_URL, badge: "거래 편의", reason: "같은 동네 직거래 가능, 털 브러시는 별매" },
    { title: "무선청소기 거치대 + 여분 필터 2개", price: 132000, image: mockImage("#4a4f3c", "#d0b04a"), url: MOCK_URL, badge: "가성비", reason: "여분 필터 포함, 무게 2.3kg로 조금 무거워요" },
    { title: "펫 전용 무선청소기 · 1년 사용", price: 145000, image: mockImage("#6b2f2f", "#e6c3a5"), url: MOCK_URL, badge: "종합 추천", reason: "털 엉킴 방지 헤드 충족, 예산 끝자락이에요" },
  ],
};

let moreCursor = 0;

/* =========================================================
   연결 지점 — 서버를 붙일 때 이 두 함수만 바꾸세요
   ========================================================= */

/** 사용자가 메시지를 보낼 때 */
async function onSend(text) {
  addMessage("user", text);
  setLoading(true);

  // ↓↓↓ 지금은 가짜 데이터. 나중에 fetch('/api/...')로 교체 ↓↓↓
  await new Promise((r) => setTimeout(r, CONFIG.mockDelayMs));
  setLoading(false);

  // 빈 결과 화면 확인용: 메시지에 "빈 결과"를 넣어 보내 보세요
  if (text.includes("빈 결과")) {
    addMessage("ai", "지금 올라온 매물 중에는 **꼭 필요한 조건을 모두 갖춘 매물이 없어요.**\n예산을 조금 올리거나, 조건 하나를 빼 보면 어떨까요?");
    renderSpec(MOCK.spec);
    renderMarket(MOCK.market);
    renderCards([]);
    return;
  }

  addMessage("ai", MOCK.reply);
  renderSpec(MOCK.spec);
  renderMarket(MOCK.market);
  renderCards(MOCK.cards);
  moreCursor = 0;
  renderMore([], MOCK.more.length);
  // ↑↑↑ 가짜 데이터 끝 ↑↑↑
}

/** "더 보기" 버튼을 눌렀을 때 */
async function onMore() {
  el.moreBtn.disabled = true;
  // ↓↓↓ 지금은 가짜 데이터 ↓↓↓
  await new Promise((r) => setTimeout(r, 400));
  const next = MOCK.more.slice(moreCursor, moreCursor + 3);
  moreCursor += next.length;
  renderMore(next, MOCK.more.length - moreCursor);
  // ↑↑↑ 가짜 데이터 끝 ↑↑↑
}

/* ---------- 입력 연결 ---------- */
function updateSendState() {
  el.sendBtn.disabled = state.loading || !el.input.value.trim();
}

function autosize() {
  el.input.style.height = "auto";
  el.input.style.height = `${Math.min(el.input.scrollHeight, 120)}px`;
}

function submitInput() {
  const text = el.input.value.trim();
  if (!text || state.loading) return;
  el.input.value = "";
  autosize();
  updateSendState();
  onSend(text);
}

el.composer.addEventListener("submit", (e) => { e.preventDefault(); submitInput(); });

el.input.addEventListener("keydown", (e) => {
  // 한글 입력(IME) 조합 중 Enter는 글자 확정용이라 보내지 않아요
  if (e.key !== "Enter" || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return;
  e.preventDefault();
  if (e.isComposing || e.keyCode === 229 || e.repeat) return;
  submitInput();
});
el.input.addEventListener("input", () => { autosize(); updateSendState(); });

document.addEventListener("click", async (e) => {
  const ex = e.target.closest("[data-example]");
  if (ex && !state.loading) { onSend(ex.dataset.example); return; }

  const cp = e.target.closest(".copy-btn");
  if (cp) {
    const ok = await copyText(cp.dataset.copy);
    if (ok) {
      cp.classList.add("is-copied");
      cp.innerHTML = `${ICON.done}<span>복사됨</span>`;
      showToast("질문을 복사했어요. 판매자 채팅에 붙여넣으세요.");
      setTimeout(() => { cp.classList.remove("is-copied"); cp.innerHTML = `${ICON.copy}<span>복사</span>`; }, 1600);
    } else {
      showToast("복사하지 못했어요. 길게 눌러 직접 복사해 주세요.");
    }
  }
});

el.moreBtn.addEventListener("click", () => onMore());

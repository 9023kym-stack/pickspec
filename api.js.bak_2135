// PickSpec: 화면(app.js)의 onSend/onMore를 실제 에이전트 서버(/api/chat, /api/more)로 연결한다.
// index.html에서 app.js 다음에 <script src="api.js"></script> 로 불러온다.
(function () {
  const KEY = 'gollajum_session';
  let sessionId = null;
  try { sessionId = localStorage.getItem(KEY); } catch (e) { sessionId = null; }
  function saveSession(id) { sessionId = id; try { id ? localStorage.setItem(KEY, id) : localStorage.removeItem(KEY); } catch (e) {} }
  // 브라우저마다 무작위 번호를 하나 정해 두고, 그 번호의 대화만 '대화 기록'에 보여 준다 (로그인 없음).
  const UID_KEY = 'pickspec_uid';
  let userId = null;
  try { userId = localStorage.getItem(UID_KEY); } catch (e) { userId = null; }
  if (!userId) {
    userId = (window.crypto && crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)).replace(/[^0-9a-zA-Z]/g, '');
    try { localStorage.setItem(UID_KEY, userId); } catch (e) {}
  }
  // 실제 서버에 연결됐으니 '예시 데이터' 표시를 숨긴다.
  const tag = document.getElementById('demoTag');
  if (tag) tag.hidden = true;
  let busy = false;

  // 답이 올 때마다 오른쪽 결과판 전체를 다시 그린다 (로딩 중에 가려졌던 이전 결과도 다시 보이게).
  // 구매 가이드(리뷰·가이드에서 찾은 확인 기준)를 '이렇게 이해했어요' 패널 아래에 붙인다.
  function esc(t) { return String(t == null ? '' : t).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function renderGuide(guide) {
    const host = document.getElementById('spec');
    if (!host) return;
    let box = document.getElementById('guideBox');
    if (!guide || !guide.criteria || !guide.criteria.length) { if (box) box.remove(); return; }
    if (!box) { box = document.createElement('div'); box.id = 'guideBox'; box.className = 'guide-box'; }
    host.after(box);
    const chips = guide.criteria.map((c) => `<span class="chip ${c.status === '물어봄' ? 'chip-asked' : ''}" title="${esc(c.why)}">${esc(c.name)}${c.status ? ` <small class="guide-st">${esc(c.status)}</small>` : ''}</span>`).join('');
    const links = (guide.sources || []).map((u, i) => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">출처 ${i + 1}</a>`).join(' · ');
    box.innerHTML = `<p class="guide-title">구매 가이드·리뷰에서 많이 보는 기준</p><div class="chips">${chips}</div><p class="guide-src">${links}</p>`;
  }

  function renderAll(data, moreItems) {
    if (typeof renderSpec === 'function' && data.spec) {
      renderSpec(data.spec);
      renderGuide(data.guide);
      // 아직 답한 조건이 없으면 빈 주문서 대신 '고르는 기준'만 보여 준다.
      const title = document.getElementById('specTitle');
      const grid = document.querySelector('#spec .spec-grid');
      const foot = document.querySelector('#spec .spec-foot');
      const hint = title && title.parentElement ? title.parentElement.querySelector('small') : null;
      const empty = data.spec.filled === false;
      if (title) title.textContent = empty ? `${data.spec.category || ''} 고르는 기준을 찾아봤어요` : '이렇게 이해했어요';
      if (grid) grid.hidden = empty;
      if (foot) foot.hidden = empty;
      if (hint) hint.hidden = empty;
      if (empty && !(data.guide && data.guide.criteria && data.guide.criteria.length)) {
        const panel = document.getElementById('specPanel'); if (panel) panel.hidden = true;
      }
    }
    if (typeof renderMarket === 'function') renderMarket(data.market || null);
    // 시세가 무엇을 기준으로 계산됐는지 보여 준다 (검색어가 달라지면 시세도 달라지므로)
    const mp = document.getElementById('marketPanel');
    if (mp) {
      let basis = document.getElementById('marketBasis');
      const terms = (data.market && data.market.search_terms) || [];
      if (terms.length) {
        if (!basis) { basis = document.createElement('p'); basis.id = 'marketBasis'; basis.className = 'market-basis'; mp.appendChild(basis); }
        basis.textContent = `번개장터에서 '${terms.join("', '")}'(으)로 찾은 매물 기준 · 판매 희망 가격이에요`;
      } else if (basis) { basis.remove(); }
    }
    if (data.cards && data.cards.length) {
      if (typeof renderCards === 'function') renderCards(data.cards);
      // renderCards가 더 보기 목록을 비우므로, 지금까지 보여 준 더 보기 전체를 다시 넣는다.
      if (typeof renderMore === 'function') renderMore(data.more_all || moreItems || [], data.remaining || 0);
    }
  }

  async function post(url, body) {
    const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const data = await res.json().catch(() => ({ error: '서버 응답을 읽지 못했어요.' }));
    if (!res.ok || data.error) throw new Error(data.error || '잠시 문제가 생겼어요.');
    return data;
  }

  // 진행 단계 이름 (서버가 보내는 도구 이름 → 쉬운 말)
  const STEP_TEXT = {
    get_template: '어떤 물건인지 파악하고 있어요',
    spec_verifier: '공식 정보와 구매 가이드를 확인하고 있어요',
    save_buying_guide: '고르는 기준을 정리하고 있어요',
    set_question_plan: '여쭤볼 질문을 준비하고 있어요',
    market_search_agent: '번개장터에서 매물을 찾고 있어요',
    filter_listings_by_budget: '예산에 맞는 매물을 고르고 있어요',
    get_ranked_listings: '조건에 맞는 순서로 고르고 있어요',
    present_cards: '추천 카드를 정리하고 있어요',
    show_more: '매물을 더 꺼내고 있어요',
    get_listings_for_review: '매물 제목을 하나씩 읽고 있어요',
    save_listing_review: '부품·다른 종류 매물을 빼고 있어요',
    get_model_candidates: '매물 제목에서 모델을 모으고 있어요',
    save_model_checks: '조건에 안 맞는 모델을 빼고 있어요',
  };
  function showStep(tool) {
    const head = document.querySelector('.loading-bubble .loading-head');
    const t = STEP_TEXT[tool];
    if (head && t) head.firstChild.textContent = t + ' ';
  }
  function markVerifying(cards) {
    const cnt = document.getElementById('cardsCount');
    if (cnt && cards && cards.some((c) => c.verifying)) cnt.textContent = '공식 스펙 확인 중… 먼저 보여 드려요';
  }

  // 스트리밍으로 받기: 진행 단계와 카드 초안을 도착하는 대로 그린다. 실패하면 기존 방식(/api/chat)으로.
  async function sendStream(text) {
    const res = await fetch('/api/chat/stream', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text, session_id: sessionId, user_id: userId }) });
    if (!res.ok || !res.body) throw new Error('stream-unavailable');
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let done = null;
    for (;;) {
      const { value, done: end } = await reader.read();
      if (end) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 2);
        if (!line.startsWith('data:')) continue;
        const msg = JSON.parse(line.slice(5));
        if (msg.type === 'session') saveSession(msg.session_id);
        else if (msg.type === 'progress') showStep(msg.tool);
        else if (msg.type === 'view') {
          if (msg.cards && msg.cards.length) { const sk = document.getElementById('skeleton'); if (sk) sk.hidden = true; }
          renderAll(msg, msg.more_items);
          markVerifying(msg.cards);
        } else if (msg.type === 'error') throw new Error(msg.error);
        else if (msg.type === 'done') done = msg;
      }
    }
    if (!done) throw new Error('잠시 문제가 생겼어요. 다시 시도해 주세요.');
    return done;
  }

  window.onSend = async function (text) {
    text = (text || '').trim();
    if (!text || busy) return;
    busy = true;
    addMessage('user', text);
    setLoading(true);
    try {
      let data;
      try {
        data = await sendStream(text);
      } catch (e) {
        if (e.message !== 'stream-unavailable') throw e;
        data = await post('/api/chat', { text, session_id: sessionId, user_id: userId });  // 스트리밍이 안 되는 환경이면 기존 방식
      }
      saveSession(data.session_id);
      if (data.reply) addMessage('ai', data.reply);
      setLoading(false);
      renderAll(data, data.more_items);
    } catch (e) {
      addMessage('ai', e.message);
    } finally {
      setLoading(false);
      busy = false;
    }
  };

  window.onMore = async function () {
    if (!sessionId || busy) return;
    busy = true;
    // 결과판을 가리지 않고(화면이 맨 위로 튀지 않게) 버튼에만 진행 표시
    const list = document.getElementById('moreList');
    const btn = document.getElementById('moreBtn');
    const btnText = document.getElementById('moreBtnText');
    const before = list ? list.children.length : 0;
    const oldText = btnText ? btnText.textContent : '';
    if (btn) btn.disabled = true;
    if (btnText) btnText.textContent = '매물을 정리하고 있어요… (20~30초)';
    try {
      const data = await post('/api/more', { session_id: sessionId, user_id: userId });
      if (data.reply) addMessage('ai', data.reply);
      renderAll(data, data.items);
      // 방금 새로 나온 첫 매물 위치로 화면을 옮긴다 (마지막으로 보던 곳에서 이어 보기)
      const first = list && list.children[before];
      if (first) first.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (e) {
      addMessage('ai', e.message);
      if (btnText) btnText.textContent = oldText;
    } finally {
      if (btn) btn.disabled = false;
      busy = false;
    }
  };
  // 새로고침하면 서버에서 지난 대화와 결과판을 다시 불러온다.
  window.addEventListener('DOMContentLoaded', restore);
  if (document.readyState !== 'loading') restore();
  let restored = false;
  async function restore() {
    if (restored || !sessionId) return;
    restored = true;
    try {
      const res = await fetch('/api/session/' + encodeURIComponent(sessionId) + '?user_id=' + encodeURIComponent(userId));
      if (!res.ok) { saveSession(null); return; }   // 지워졌거나 다른 브라우저의 대화
      const data = await res.json();
      (data.messages || []).forEach((m) => addMessage(m.role, m.text));
      renderAll(data, data.more_items);
    } catch (e) { /* 불러오기 실패 시 새 대화로 시작 */ }
  }

  // 처음부터 다시 하고 싶을 때: 브라우저 콘솔이나 버튼에서 gollajumNewChat() 호출
  window.gollajumNewChat = function () { saveSession(null); location.reload(); };

  // ---- 대화 기록: 왼쪽에서 열리는 목록. 누르면 그 상담(대화·조건·추천 카드)을 다시 연다 ----
  function timeAgo(iso) {
    const t = Date.parse(iso || ''); if (!t) return '';
    const m = Math.floor((Date.now() - t) / 60000);
    if (m < 1) return '방금'; if (m < 60) return m + '분 전';
    const h = Math.floor(m / 60); if (h < 24) return h + '시간 전';
    const d = new Date(t); return (d.getMonth() + 1) + '월 ' + d.getDate() + '일';
  }
  function buildDrawer() {
    let dr = document.getElementById('historyDrawer');
    if (dr) return dr;
    dr = document.createElement('div');
    dr.id = 'historyDrawer'; dr.className = 'history-drawer'; dr.hidden = true;
    dr.innerHTML = `<div class="history-dim" data-close="1"></div>
      <aside class="history-panel" role="dialog" aria-label="대화 기록">
        <div class="history-head"><strong>대화 기록</strong><button type="button" class="history-x" data-close="1" aria-label="닫기">✕</button></div>
        <button type="button" class="history-new">+ 새 상담 시작</button>
        <p class="history-note">이 브라우저에서 한 상담만 보여요.</p>
        <ul class="history-list" id="historyList"><li class="history-empty">불러오는 중…</li></ul>
      </aside>`;
    document.body.appendChild(dr);
    dr.addEventListener('click', async (e) => {
      if (e.target.closest('[data-close]')) { dr.hidden = true; return; }
      if (e.target.closest('.history-new')) { window.gollajumNewChat(); return; }
      const del = e.target.closest('.history-del');
      if (del) {
        e.stopPropagation();
        const id = del.dataset.id;
        if (!confirm('이 상담 기록을 지울까요?')) return;
        await fetch('/api/session/' + encodeURIComponent(id) + '?user_id=' + encodeURIComponent(userId), { method: 'DELETE' }).catch(() => {});
        if (id === sessionId) { window.gollajumNewChat(); return; }
        loadHistory();
        return;
      }
      const item = e.target.closest('.history-item');
      if (item && item.dataset.id !== sessionId) { saveSession(item.dataset.id); location.reload(); }
      else if (item) dr.hidden = true;
    });
    return dr;
  }
  async function loadHistory() {
    const list = document.getElementById('historyList');
    if (!list) return;
    try {
      const res = await fetch('/api/sessions?user_id=' + encodeURIComponent(userId));
      const data = await res.json();
      const items = data.items || [];
      if (!items.length) { list.innerHTML = '<li class="history-empty">아직 저장된 상담이 없어요.</li>'; return; }
      list.innerHTML = items.map((it) => `<li class="history-item ${it.session_id === sessionId ? 'is-current' : ''}" data-id="${esc(it.session_id)}">
          <span class="history-title">${esc(it.title || '새 상담')}</span>
          <span class="history-time">${esc(timeAgo(it.updated_at))}</span>
          <button type="button" class="history-del" data-id="${esc(it.session_id)}" aria-label="기록 지우기">✕</button>
        </li>`).join('');
    } catch (e) { list.innerHTML = '<li class="history-empty">기록을 불러오지 못했어요.</li>'; }
  }
  window.pickspecOpenHistory = function () { const dr = buildDrawer(); dr.hidden = false; loadHistory(); };
})();

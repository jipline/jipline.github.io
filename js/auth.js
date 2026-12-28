/* 집라인 (JIPLINE) 로그인 · 회원 · 찜 · 문의 연동 (Supabase 서울 리전 ap-northeast-2)
 * - 공개(publishable) 키만 사용한다. Secret Key(service_role)는 절대 여기에 넣지 않는다.
 * - 접근 제어는 Supabase RLS가 강제한다 (profiles/saved_zones/saved_items는 본인 것만,
 *   inquiries는 누구나 insert(consent_privacy=true인 경우만) · 본인 것만 select).
 * - 다른 스크립트(메인 지도 스크립트)는 window.JPAuth 로만 접근한다.
 */
(function () {
  'use strict';

  var SUPABASE_URL = 'https://lkxovohfosqjcaihtozw.supabase.co';
  var SUPABASE_KEY = 'sb_publishable_s1p350UtuJ9ZH-EwbZtWaA_hFqF7B0v';
  var FREE_ZONE_LIMIT = 1;
  var FREE_ZONE_LIMIT_MSG = '무료 회원은 관심 구역 1곳까지 저장할 수 있어요. 추가 구역 알림은 유료 플랜에서 열릴 예정이에요.';
  var FREE_ITEM_LIMIT = 7;
  var FREE_ITEM_LIMIT_MSG = '무료 회원은 관심 물건 7건까지 저장할 수 있어요. 추가 물건 알림은 유료 플랜에서 열릴 예정이에요.';

  var sb = null;
  try {
    if (window.supabase && typeof window.supabase.createClient === 'function') {
      sb = window.supabase.createClient(SUPABASE_URL, SUPABASE_KEY, {
        auth: {
          persistSession: true,
          autoRefreshToken: true,
          detectSessionInUrl: true,
          flowType: 'pkce'
        }
      });
    }
  } catch (e) {
    sb = null;
  }

  var state = { session: null, profile: null, zones: [], items: [], ready: false };
  var listeners = [];
  var loadSeq = 0;
  var toastTimer = 0;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (ch) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
    });
  }
  function safeAvatar(u) {
    var s = String(u || '').trim();
    return /^(https?:)?\/\//i.test(s) ? s : '';
  }
  function guLabel(k) {
    if (!k) return '';
    try {
      var m = window.__MAP__ && window.__MAP__.manifest;
      var gus = (m && m.gus) || [];
      for (var i = 0; i < gus.length; i++) {
        if (gus[i].key === k) return ((gus[i].region ? gus[i].region + ' ' : '') + gus[i].name).trim();
      }
    } catch (e) {}
    return k;
  }
  function notify(msg) {
    var el = document.getElementById('jpToast');
    if (!el) return;
    el.textContent = String(msg || '');
    el.classList.add('on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.remove('on'); }, 3200);
  }
  function emit() {
    for (var i = 0; i < listeners.length; i++) {
      try { listeners[i](state); } catch (e) {}
    }
  }
  function onChange(fn) {
    if (typeof fn !== 'function') return function () {};
    listeners.push(fn);
    try { fn(state); } catch (e) {}
    return function () { listeners = listeners.filter(function (f) { return f !== fn; }); };
  }

  // ---------- 식별자 ----------
  // saved_zones.zone_id: 화면 로드 순서와 무관한 안정 키(구역 key, 없으면 id)
  function zoneStableId(z) { return String((z && (z.key || z.name)) || (z && z.id)); }
  function findZoneRow(z) {
    if (!z) return null;
    var gk = z.guKey || '', sid = zoneStableId(z);
    for (var i = 0; i < state.zones.length; i++) {
      var r = state.zones[i];
      if (r.gu_key === gk && String(r.zone_id) === sid) return r;
    }
    return null;
  }
  function isZoneSaved(z) { return !!findZoneRow(z); }
  function findItemRow(it) {
    if (!it) return null;
    var cc = it.courtCode || '', sa = it.saNo || '', ser = String(it.mokmulSer == null ? '' : it.mokmulSer);
    for (var i = 0; i < state.items.length; i++) {
      var r = state.items[i];
      if (String(r.court_code) === cc && String(r.sa_no) === sa && String(r.mokmul_ser) === ser) return r;
    }
    return null;
  }
  function isItemSaved(it) { return !!findItemRow(it); }

  function isPro() { return !!(state.profile && state.profile.plan === 'pro'); }
  function planOf() { return isPro() ? 'pro' : 'free'; }

  // ---------- 데이터 로딩 ----------
  function fallbackProfile(user) {
    var md = (user && user.user_metadata) || {};
    return {
      id: user && user.id,
      nickname: md.name || md.full_name || md.nickname || (user && user.email) || '집라인 회원',
      email: (user && user.email) || null,
      avatar_url: md.avatar_url || md.picture || null,
      plan: 'free',
      member_type: null
    };
  }
  function applySession(session) {
    state.session = session || null;
    if (!session || !session.user) {
      state.profile = null; state.zones = []; state.items = []; state.ready = true;
      emit();
      return Promise.resolve();
    }
    if (!sb) { state.ready = true; emit(); return Promise.resolve(); }
    var my = ++loadSeq;
    var uid = session.user.id;
    return Promise.resolve()
      .then(function () { return sb.from('profiles').select('*').eq('id', uid).maybeSingle(); })
      .then(function (res) {
        if (my !== loadSeq) return null;
        state.profile = (res && res.data) || fallbackProfile(session.user);
        return Promise.all([
          sb.from('saved_zones').select('*').order('created_at', { ascending: true }),
          sb.from('saved_items').select('*').order('created_at', { ascending: true })
        ]);
      })
      .then(function (arr) {
        if (my !== loadSeq || !arr) return;
        state.zones = (arr[0] && arr[0].data) || [];
        state.items = (arr[1] && arr[1].data) || [];
        state.ready = true;
        emit();
      })
      .catch(function (e) {
        if (my !== loadSeq) return;
        state.profile = state.profile || fallbackProfile(session.user);
        state.ready = true;
        emit();
      });
  }
  function refreshLists() {
    if (!sb || !state.session || !state.session.user) return Promise.resolve();
    var my = loadSeq;
    return Promise.all([
      sb.from('saved_zones').select('*').order('created_at', { ascending: true }),
      sb.from('saved_items').select('*').order('created_at', { ascending: true }),
      sb.from('profiles').select('*').eq('id', state.session.user.id).maybeSingle()
    ]).then(function (arr) {
      if (my !== loadSeq) return;
      state.zones = (arr[0] && arr[0].data) || state.zones;
      state.items = (arr[1] && arr[1].data) || state.items;
      if (arr[2] && arr[2].data) state.profile = arr[2].data;
      emit();
    }).catch(function () {});
  }

  // ---------- 로그인 / 로그아웃 ----------
  function signInWithKakao() {
    if (!sb) { notify('로그인 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.'); return; }
    var btn = document.getElementById('kakaoLoginBtn');
    if (btn) { btn.disabled = true; btn.textContent = '카카오로 이동 중…'; }
    var restore = function () { if (btn) { btn.disabled = false; btn.textContent = '💬 카카오로 1초 시작하기'; } };
    try {
      sb.auth.signInWithOAuth({
        provider: 'kakao',
        options: { redirectTo: window.location.origin + '/' }
      }).then(function (res) {
        if (res && res.error) { restore(); notify('카카오 로그인을 시작하지 못했어요: ' + (res.error.message || res.error)); }
      }).catch(function () {
        restore();
        notify('카카오 로그인을 시작하지 못했어요. 잠시 후 다시 시도해 주세요.');
      });
    } catch (e) {
      restore();
      notify('카카오 로그인을 시작하지 못했어요. 잠시 후 다시 시도해 주세요.');
    }
  }
  function signOut() {
    if (!sb) { closeAll(); return Promise.resolve(); }
    return sb.auth.signOut().then(function () {
      closeAll();
      notify('로그아웃되었습니다.');
    }).catch(function () {
      closeAll();
      notify('로그아웃에 실패했어요. 잠시 후 다시 시도해 주세요.');
    });
  }

  // ---------- 관심 구역 찜 ----------
  function toggleZone(z) {
    if (!z) return Promise.resolve(false);
    if (!state.session || !state.session.user) { openLogin(); return Promise.resolve(false); }
    if (!sb) { notify('저장 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.'); return Promise.resolve(false); }
    var row = findZoneRow(z);
    if (row) {
      return sb.from('saved_zones').delete().eq('id', row.id).then(function (res) {
        if (res && res.error) { notify('관심 구역 해제에 실패했어요: ' + (res.error.message || '')); return false; }
        state.zones = state.zones.filter(function (x) { return x.id !== row.id; });
        emit(); notify('관심 구역에서 해제했어요.');
        return true;
      }).catch(function () { notify('관심 구역 해제에 실패했어요. 잠시 후 다시 시도해 주세요.'); return false; });
    }
    if (planOf() === 'free' && state.zones.length >= FREE_ZONE_LIMIT) {
      notify(FREE_ZONE_LIMIT_MSG);
      return Promise.resolve(false);
    }
    var payload = {
      user_id: state.session.user.id,
      gu_key: z.guKey || '',
      zone_id: zoneStableId(z),
      zone_name: z.name || z.key || ''
    };
    return sb.from('saved_zones').insert(payload).select().single().then(function (res) {
      if (res && res.error) {
        var m = String(res.error.message || '');
        if (m.indexOf('FREE_ZONE_LIMIT_EXCEEDED') >= 0) { notify(FREE_ZONE_LIMIT_MSG); return false; }
        if (m.indexOf('duplicate key') >= 0) { return refreshLists().then(function () { return true; }); }
        notify('관심 구역 저장에 실패했어요: ' + m);
        return false;
      }
      if (res && res.data) state.zones.push(res.data);
      emit(); notify('관심 구역으로 저장했어요. ⭐');
      return true;
    }).catch(function () { notify('관심 구역 저장에 실패했어요. 잠시 후 다시 시도해 주세요.'); return false; });
  }

  // ---------- 관심 물건 찜 ----------
  function toggleItem(it) {
    if (!it) return Promise.resolve(false);
    if (!state.session || !state.session.user) { openLogin(); return Promise.resolve(false); }
    if (!sb) { notify('저장 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.'); return Promise.resolve(false); }
    var row = findItemRow(it);
    if (row) {
      return sb.from('saved_items').delete().eq('id', row.id).then(function (res) {
        if (res && res.error) { notify('관심 물건 해제에 실패했어요: ' + (res.error.message || '')); return false; }
        state.items = state.items.filter(function (x) { return x.id !== row.id; });
        emit(); notify('관심 물건에서 해제했어요.');
        return true;
      }).catch(function () { notify('관심 물건 해제에 실패했어요. 잠시 후 다시 시도해 주세요.'); return false; });
    }
    if (planOf() === 'free' && state.items.length >= FREE_ITEM_LIMIT) {
      notify(FREE_ITEM_LIMIT_MSG);
      return Promise.resolve(false);
    }
    var payload = {
      user_id: state.session.user.id,
      court_code: it.courtCode || '',
      sa_no: it.saNo || '',
      mokmul_ser: String(it.mokmulSer == null ? '' : it.mokmulSer),
      address_snapshot: it.addr || ''
    };
    return sb.from('saved_items').insert(payload).select().single().then(function (res) {
      if (res && res.error) {
        var m = String(res.error.message || '');
        if (m.indexOf('FREE_ITEM_LIMIT_EXCEEDED') >= 0) { notify(FREE_ITEM_LIMIT_MSG); return false; }
        if (m.indexOf('duplicate key') >= 0) { return refreshLists().then(function () { return true; }); }
        notify('관심 물건 저장에 실패했어요: ' + m);
        return false;
      }
      if (res && res.data) state.items.push(res.data);
      emit(); notify('관심 물건으로 저장했어요. ♡');
      return true;
    }).catch(function () { notify('관심 물건 저장에 실패했어요. 잠시 후 다시 시도해 주세요.'); return false; });
  }

  function removeZoneRow(id) {
    if (!sb || !state.session) return Promise.resolve();
    return sb.from('saved_zones').delete().eq('id', id).then(function (res) {
      if (res && res.error) { notify('삭제에 실패했어요: ' + (res.error.message || '')); return; }
      state.zones = state.zones.filter(function (x) { return x.id !== id; });
      emit(); notify('관심 구역에서 삭제했어요.');
    }).catch(function () { notify('삭제에 실패했어요. 잠시 후 다시 시도해 주세요.'); });
  }
  function removeItemRow(id) {
    if (!sb || !state.session) return Promise.resolve();
    return sb.from('saved_items').delete().eq('id', id).then(function (res) {
      if (res && res.error) { notify('삭제에 실패했어요: ' + (res.error.message || '')); return; }
      state.items = state.items.filter(function (x) { return x.id !== id; });
      emit(); notify('관심 물건에서 삭제했어요.');
    }).catch(function () { notify('삭제에 실패했어요. 잠시 후 다시 시도해 주세요.'); });
  }

  // ---------- 선택 태그 (profiles.member_type) ----------
  function setMemberType(type) {
    if (type !== 'investor' && type !== 'realtor') return Promise.resolve();
    if (!state.session || !state.session.user) { openLogin(); return Promise.resolve(); }
    if (!sb) { notify('저장 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.'); return Promise.resolve(); }
    var btns = document.querySelectorAll('[data-member-type]');
    for (var i = 0; i < btns.length; i++) btns[i].disabled = true;
    return sb.from('profiles').update({ member_type: type }).eq('id', state.session.user.id).select().single().then(function (res) {
      for (var j = 0; j < btns.length; j++) btns[j].disabled = false;
      if (res && res.error) { notify('태그 저장에 실패했어요: ' + (res.error.message || '')); return; }
      if (res && res.data) state.profile = res.data;
      else if (state.profile) state.profile.member_type = type;
      emit();
      notify('저장했어요 · ' + (type === 'investor' ? '일반 투자자' : '공인중개사'));
    }).catch(function () {
      for (var k = 0; k < btns.length; k++) btns[k].disabled = false;
      notify('태그 저장에 실패했어요. 잠시 후 다시 시도해 주세요.');
    });
  }

  // ---------- 문의 접수 (서울 리전 inquiries 테이블) ----------
  function insertInquiry(row) {
    if (!sb) return Promise.resolve({ error: { message: 'Supabase를 불러오지 못했습니다' } });
    var payload = {
      kind: row.kind || 'general',
      name: row.name,
      phone: row.phone,
      message: row.message || null,
      item_ref: row.item_ref || null,
      consent_privacy: true
    };
    if (state.session && state.session.user && state.session.user.id) payload.user_id = state.session.user.id;
    try {
      return sb.from('inquiries').insert(payload).then(function (res) {
        return { error: (res && res.error) || null };
      }, function (e) {
        return { error: { message: String((e && e.message) || e) } };
      });
    } catch (e) {
      return Promise.resolve({ error: { message: String((e && e.message) || e) } });
    }
  }

  // ---------- UI: 헤더 버튼 ----------
  function renderHeader() {
    var btn = document.getElementById('authBtn');
    if (!btn) return;
    var u = state.session && state.session.user;
    if (!u) {
      btn.className = 'toplink auth-btn';
      btn.setAttribute('aria-label', '로그인');
      btn.title = '카카오로 1초 로그인';
      btn.innerHTML = '👤 로그인';
      return;
    }
    var p = state.profile || fallbackProfile(u);
    var nick = String(p.nickname || '내 정보');
    var shortNick = nick.length > 7 ? nick.slice(0, 7) + '…' : nick;
    var ava = safeAvatar(p.avatar_url);
    btn.className = 'toplink auth-btn in';
    btn.setAttribute('aria-label', '내 정보 열기');
    btn.title = '내 정보 · ' + nick;
    btn.innerHTML = (ava ? '<img class="auth-ava" src="' + esc(ava) + '" alt="" referrerpolicy="no-referrer">' : '👤')
      + '<span class="auth-nick">' + esc(shortNick) + '</span>';
  }

  // ---------- UI: 모달 열기/닫기 ----------
  var lastFocus = null;
  function openOverlay(id) {
    var ov = document.getElementById(id);
    if (!ov) return;
    if (!lastFocus) lastFocus = document.activeElement;
    ov.hidden = false;
    setTimeout(function () {
      var x = ov.querySelector('.jp-x');
      if (x) { try { x.focus({ preventScroll: true }); } catch (e) {} }
    }, 30);
  }
  function closeOverlay(id) {
    var ov = document.getElementById(id);
    if (!ov || ov.hidden) return;
    ov.hidden = true;
    if (lastFocus && lastFocus.focus && !document.querySelector('.jp-ov:not([hidden])')) {
      try { lastFocus.focus({ preventScroll: true }); } catch (e) {}
      lastFocus = null;
    }
  }
  function openLogin() { closeOverlay('meOverlay'); openOverlay('authOverlay'); }
  function openMe() { closeOverlay('authOverlay'); renderMe(); openOverlay('meOverlay'); }
  function closeAll() { closeOverlay('authOverlay'); closeOverlay('meOverlay'); }

  // ---------- UI: 내 정보 모달 내용 ----------
  function itemLabelFor(row) {
    var map = window.__MAP__;
    if (map && typeof map.findItemByRef === 'function') {
      try {
        var it = map.findItemByRef(row.court_code, row.sa_no, row.mokmul_ser);
        if (it) {
          return {
            title: (it.srnSaNo || row.sa_no || '경매 물건') + ' · 물건 ' + it.mokmulSer,
            sub: (it.usg ? it.usg + ' · ' : '') + (it.addr || row.address_snapshot || '')
          };
        }
      } catch (e) {}
    }
    return {
      title: (row.sa_no || '경매 물건') + (row.mokmul_ser ? ' · 물건 ' + row.mokmul_ser : ''),
      sub: row.address_snapshot || ''
    };
  }
  function renderMe() {
    var u = state.session && state.session.user;
    if (!u) return;
    var p = state.profile || fallbackProfile(u);
    var nick = String(p.nickname || '집라인 회원');
    var ava = safeAvatar(p.avatar_url);
    var avaEl = document.getElementById('meAva');
    if (avaEl) {
      avaEl.innerHTML = ava ? '<img src="' + esc(ava) + '" alt="" referrerpolicy="no-referrer" style="width:100%;height:100%;object-fit:cover;">' : '👤';
    }
    var nickEl = document.getElementById('meNick');
    if (nickEl) nickEl.textContent = nick;
    var planEl = document.getElementById('mePlan');
    var nz = state.zones.length;
    var ni = state.items.length;
    if (planEl) {
      if (isPro()) planEl.innerHTML = '<span class="pro">유료 회원</span> · 관심 구역 ' + nz + '곳 · 관심 물건 ' + ni + '건';
      else planEl.innerHTML = '<span class="free">무료 회원</span> · 관심 구역 ' + nz + '/' + FREE_ZONE_LIMIT + '곳 · 관심 물건 ' + ni + '/' + FREE_ITEM_LIMIT + '건';
    }
    var mt = p.member_type;
    var btns = document.querySelectorAll('[data-member-type]');
    for (var i = 0; i < btns.length; i++) {
      var on = btns[i].getAttribute('data-member-type') === mt;
      btns[i].classList.toggle('on', on);
      btns[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    var zc = document.getElementById('meZoneCount'); if (zc) zc.textContent = nz ? nz + '곳' : '';
    var ic = document.getElementById('meItemCount'); if (ic) ic.textContent = state.items.length ? state.items.length + '건' : '';
    var zl = document.getElementById('meZoneLimit'); if (zl) zl.hidden = !(planOf() === 'free' && nz >= FREE_ZONE_LIMIT);
    var zbox = document.getElementById('meZones');
    if (zbox) {
      if (!nz) zbox.innerHTML = '<p class="jp-empty">아직 찜한 관심 구역이 없어요. 지도에서 정비구역을 누르고 <b>☆ 관심 구역 찜하기</b>를 눌러 보세요.</p>';
      else zbox.innerHTML = state.zones.map(function (r) {
        return '<div class="jp-row" data-zone-row="' + esc(r.id) + '"><div class="jp-row-main"><div class="jp-row-t">⭐ ' + esc(r.zone_name || r.zone_id) + '</div><div class="jp-row-s">' + esc(guLabel(r.gu_key)) + ' · 저장한 정비구역</div></div><button type="button" class="jp-row-x" data-zone-del="' + esc(r.id) + '" aria-label="관심 구역 삭제">삭제</button></div>';
      }).join('');
    }
    var ibox = document.getElementById('meItems');
    if (ibox) {
      if (!state.items.length) ibox.innerHTML = '<p class="jp-empty">아직 찜한 경매 물건이 없어요. 지도에서 물건 핀을 눌러 상세 창의 <b>♡ 찜</b>을 눌러 보세요.</p>';
      else ibox.innerHTML = state.items.map(function (r) {
        var lab = itemLabelFor(r);
        return '<div class="jp-row" data-item-row="' + esc(r.id) + '"><div class="jp-row-main"><div class="jp-row-t">♡ ' + esc(lab.title) + '</div><div class="jp-row-s">' + esc(lab.sub) + '</div></div><button type="button" class="jp-row-x" data-item-del="' + esc(r.id) + '" aria-label="관심 물건 삭제">삭제</button></div>';
      }).join('');
    }
  }

  // ---------- UI 바인딩 ----------
  function bindUI() {
    var authBtn = document.getElementById('authBtn');
    if (authBtn) authBtn.addEventListener('click', function () {
      if (state.session && state.session.user) openMe(); else openLogin();
    });
    var aOv = document.getElementById('authOverlay');
    var aClose = document.getElementById('authClose');
    if (aClose) aClose.addEventListener('click', function () { closeOverlay('authOverlay'); });
    if (aOv) aOv.addEventListener('click', function (e) { if (e.target === aOv) closeOverlay('authOverlay'); });
    var kBtn = document.getElementById('kakaoLoginBtn');
    if (kBtn) kBtn.addEventListener('click', signInWithKakao);

    var mOv = document.getElementById('meOverlay');
    var mClose = document.getElementById('meClose');
    if (mClose) mClose.addEventListener('click', function () { closeOverlay('meOverlay'); });
    if (mOv) mOv.addEventListener('click', function (e) { if (e.target === mOv) closeOverlay('meOverlay'); });
    var logout = document.getElementById('meLogout');
    if (logout) logout.addEventListener('click', signOut);

    // ESC: 집라인 로그인/내 정보 모달이 열려 있으면 그것만 닫는다 (캡처 단계에서 먼저 처리해
    // 뒤의 문의 모달·팝업·PWA 안내까지 함께 닫히지 않게 한다)
    document.addEventListener('keydown', function (e) {
      if (!(e.key === 'Escape' || e.keyCode === 27)) return;
      var me = document.getElementById('meOverlay'), au = document.getElementById('authOverlay');
      if (me && !me.hidden) { e.stopImmediatePropagation(); e.preventDefault(); closeOverlay('meOverlay'); return; }
      if (au && !au.hidden) { e.stopImmediatePropagation(); e.preventDefault(); closeOverlay('authOverlay'); }
    }, true);

    // 선택 태그 1클릭 저장
    var typeBtns = document.querySelectorAll('[data-member-type]');
    for (var i = 0; i < typeBtns.length; i++) {
      typeBtns[i].addEventListener('click', function () {
        setMemberType(this.getAttribute('data-member-type'));
      });
    }
    // 목록 삭제 (위임)
    if (mOv) mOv.addEventListener('click', function (e) {
      var t = e.target;
      if (!t || !t.closest) return;
      var zd = t.closest('[data-zone-del]');
      if (zd) { removeZoneRow(Number(zd.getAttribute('data-zone-del'))); return; }
      var id = t.closest('[data-item-del]');
      if (id) { removeItemRow(Number(id.getAttribute('data-item-del'))); }
    });
  }

  function start() {
    bindUI();
    onChange(function () { renderHeader(); var me = document.getElementById('meOverlay'); if (me && !me.hidden) renderMe(); });
    renderHeader();
    if (!sb) { state.ready = true; emit(); return; }
    try {
      sb.auth.onAuthStateChange(function (event, session) {
        if (event === 'INITIAL_SESSION' || event === 'SIGNED_IN' || event === 'TOKEN_REFRESHED' || event === 'SIGNED_OUT' || event === 'USER_UPDATED') {
          applySession(session);
        }
      });
    } catch (e) {}
    sb.auth.getSession().then(function (res) {
      if (res && res.data && res.data.session) applySession(res.data.session);
      else { state.ready = true; emit(); }
    }).catch(function () { state.ready = true; emit(); });
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();

  window.JPAuth = {
    client: sb,
    state: state,
    onChange: onChange,
    isZoneSaved: isZoneSaved,
    isItemSaved: isItemSaved,
    toggleZone: toggleZone,
    toggleItem: toggleItem,
    removeZoneRow: removeZoneRow,
    removeItemRow: removeItemRow,
    setMemberType: setMemberType,
    insertInquiry: insertInquiry,
    openLogin: openLogin,
    openMe: openMe,
    closeAll: closeAll,
    signInWithKakao: signInWithKakao,
    signOut: signOut,
    notify: notify,
    FREE_ZONE_LIMIT_MSG: FREE_ZONE_LIMIT_MSG,
    FREE_ITEM_LIMIT_MSG: FREE_ITEM_LIMIT_MSG
  };
})();

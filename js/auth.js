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
  var REF_STORAGE_KEY = 'jipline_ref_code';
  var REFERRAL_TARGET = 3;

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

  var state = { session: null, profile: null, zones: [], items: [], membership: null, ready: false, inviteBusy: false, lastResetReason: null };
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

  function isAdmin() { return !!(state.profile && state.profile.is_admin === true); }
  function isPro() { return !!(state.profile && state.profile.plan === 'pro'); }
  function tsMs(v) { if (!v) return 0; var t = new Date(v).getTime(); return isNaN(t) ? 0 : t; }
  function trialActive() { return !!(state.profile && tsMs(state.profile.trial_ends_at) > Date.now()); }
  function bonusActive() { return !!(state.profile && tsMs(state.profile.referral_bonus_ends_at) > Date.now()); }
  // Pro · 관리자 · 7일 무제한 체험 중 · 30일 무제한 보너스 기간 → 무제한 (그 외 무료: 1곳 · 7건)
  function isUnlimited() { return isAdmin() || isPro() || trialActive() || bonusActive(); }
  function planOf() { return isUnlimited() ? 'pro' : 'free'; }
  function daysLeft(v) { var ms = tsMs(v) - Date.now(); return Math.max(0, Math.ceil(ms / 86400000)); }
  function tierInfo() {
    var p = state.profile || {};
    if (p.is_admin === true) return { key: 'admin', label: '관리자' };
    if (p.plan === 'pro') return { key: 'pro', label: 'Pro' };
    if (bonusActive()) return { key: 'bonus', label: '30일 무제한 보너스 (D-' + daysLeft(p.referral_bonus_ends_at) + ')' };
    if (trialActive()) return { key: 'trial', label: '7일 무제한 체험 중 (D-' + daysLeft(p.trial_ends_at) + ')' };
    return { key: 'free', label: '무료 (1곳 · 7건)' };
  }

  // ---------- ?ref= 친구 초대 코드 캡처 (페이지 진입 즉시 localStorage 보관) ----------
  function captureRefFromUrl() {
    try {
      var u = new URL(window.location.href);
      var ref = u.searchParams.get('ref');
      if (!ref) return;
      var code = String(ref).trim().toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 16);
      if (code) { try { localStorage.setItem(REF_STORAGE_KEY, code); } catch (e) {} }
      u.searchParams.delete('ref');
      var qs = u.searchParams.toString();
      try { window.history.replaceState(null, '', u.pathname + (qs ? '?' + qs : '') + u.hash); } catch (e2) {}
    } catch (e) {}
  }
  captureRefFromUrl();
  function getPendingRef() { try { return localStorage.getItem(REF_STORAGE_KEY) || ''; } catch (e) { return ''; } }
  function clearPendingRef() { try { localStorage.removeItem(REF_STORAGE_KEY); } catch (e) {} }

  function applyPendingInvite(uid) {
    if (!sb || !uid || state.inviteBusy) return Promise.resolve(null);
    var code = getPendingRef();
    if (!code) return Promise.resolve(null);
    state.inviteBusy = true;
    return sb.rpc('apply_invite_code', { p_code: code }).then(function (res) {
      state.inviteBusy = false;
      if (res && res.error) return null; // 일시 오류 — 다음 접속에 다시 시도
      var d = (res && res.data) || null;
      if (!d) return null;
      if (d.ok) {
        clearPendingRef();
        if (d.applied) notify('🎁 친구 초대가 연결되었어요!');
      } else if (d.error === 'INVALID_CODE' || d.error === 'SELF_INVITE' || d.error === 'ALREADY_INVITED' || d.error === 'EMPTY_CODE' || d.error === 'PROFILE_NOT_FOUND') {
        clearPendingRef();
        if (d.error === 'SELF_INVITE') notify('내 초대 링크로는 초대할 수 없어요.');
      }
      return d;
    }).catch(function () { state.inviteBusy = false; return null; });
  }

  function syncMembership() {
    if (!sb || !state.session || !state.session.user) return Promise.resolve(null);
    var my = loadSeq;
    return sb.rpc('check_and_sync_membership').then(function (res) {
      if (res && res.error) return null;
      var d = (res && res.data) || null;
      if (!d || d.ok !== true || my !== loadSeq) return null;
      state.membership = d;
      if (state.profile) {
        if (d.invite_code != null) state.profile.invite_code = d.invite_code;
        if (d.plan != null) state.profile.plan = d.plan;
        if (d.is_admin != null) state.profile.is_admin = d.is_admin;
        if ('trial_ends_at' in d) state.profile.trial_ends_at = d.trial_ends_at;
        if ('referral_bonus_ends_at' in d) state.profile.referral_bonus_ends_at = d.referral_bonus_ends_at;
        if (d.bonus_used != null) state.profile.referral_bonus_used = d.bonus_used;
        if ('invited_by' in d) state.profile.invited_by = d.invited_by;
        if (d.referral_qualified != null) state.profile.referral_qualified = d.referral_qualified;
        if ('last_active_at' in d) state.profile.last_active_at = d.last_active_at;
      }
      if (d.reset_triggered === true) {
        state.zones = [];
        state.items = [];
        emit();
        showResetModal(d.reason);
      } else {
        emit();
      }
      return d;
    }).catch(function () { return null; });
  }

  function showResetModal(reason) {
    state.lastResetReason = reason || 'trial';
    var ov = document.getElementById('resetOverlay');
    if (!ov) return;
    closeOverlay('meOverlay'); closeOverlay('authOverlay');
    openOverlay('resetOverlay');
  }

  function inviteUrl() {
    var code = (state.profile && state.profile.invite_code) || (state.membership && state.membership.invite_code) || '';
    return code ? ('https://jipline.kr/?ref=' + encodeURIComponent(code)) : '';
  }
  function renderInvite() {
    if (!document.getElementById('meInvite')) return;
    var p = state.profile || {};
    var m = state.membership || {};
    var q = Number(m.qualified_count != null ? m.qualified_count : 0) || 0;
    if (q < 0) q = 0;
    var used = p.referral_bonus_used === true || m.bonus_used === true;
    var shown = used ? REFERRAL_TARGET : Math.min(REFERRAL_TARGET, q);
    var prog = document.getElementById('meInviteProg');
    if (prog) prog.innerHTML = '초대 완료 <b>' + q + '</b> / ' + REFERRAL_TARGET + '명';
    var bar = document.getElementById('meInviteBar');
    if (bar) bar.style.width = Math.round((shown / REFERRAL_TARGET) * 100) + '%';
    var wrap = document.getElementById('meInviteBarWrap');
    if (wrap) wrap.setAttribute('aria-valuenow', String(shown));
    var done = document.getElementById('meInviteDone');
    if (done) done.hidden = !used;
    var link = inviteUrl();
    var input = document.getElementById('meInviteLink');
    if (input) input.value = link || '초대 코드를 불러오는 중…';
    var copy = document.getElementById('meInviteCopy');
    if (copy) copy.disabled = !link;
    var share = document.getElementById('meInviteShare');
    if (share) share.disabled = !link;
  }
  function copyInviteLink() {
    var url = inviteUrl();
    if (!url) { notify('초대 링크를 아직 불러오지 못했어요. 잠시 후 다시 시도해 주세요.'); return Promise.resolve(false); }
    function fallback() {
      var ok = false;
      try {
        var input = document.getElementById('meInviteLink');
        if (input) { input.focus(); input.select(); try { input.setSelectionRange(0, 9999); } catch (e) {} }
        ok = !!(document.execCommand && document.execCommand('copy'));
      } catch (e) {}
      notify(ok ? '초대 링크를 복사했어요. 친구에게 보내 보세요!' : '초대 링크를 길게 눌러 복사해 주세요.');
      return ok;
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(url).then(function () {
        notify('초대 링크를 복사했어요. 친구에게 보내 보세요!');
        return true;
      }).catch(function () { return fallback(); });
    }
    return Promise.resolve(fallback());
  }
  function shareInvite() {
    var url = inviteUrl();
    if (!url) { notify('초대 링크를 아직 불러오지 못했어요. 잠시 후 다시 시도해 주세요.'); return; }
    var data = { title: '집라인 — 정비구역·경매지도', text: '집라인 가입하고 7일 무제한으로 정비구역·경매 물건을 확인해 보세요.', url: url };
    if (navigator.share) {
      try {
        Promise.resolve(navigator.share(data)).catch(function (e) {
          if (e && e.name === 'AbortError') return;
          copyInviteLink();
        });
        return;
      } catch (e) {}
    }
    copyInviteLink();
  }

  // ---------- 데이터 로딩 ----------
  function fallbackProfile(user) {
    var md = (user && user.user_metadata) || {};
    return {
      id: user && user.id,
      nickname: md.name || md.full_name || md.nickname || (user && user.email) || '집라인 회원',
      email: (user && user.email) || null,
      avatar_url: md.avatar_url || md.picture || null,
      plan: 'free',
      is_admin: false,
      member_type: null,
      invite_code: null,
      trial_ends_at: null,
      referral_bonus_used: false,
      referral_bonus_ends_at: null
    };
  }
  function applySession(session) {
    state.session = session || null;
    if (!session || !session.user) {
      state.profile = null; state.zones = []; state.items = []; state.membership = null; state.ready = true;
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
        // ?ref= 초대 코드가 있으면 로그인 직후 1회 적용 → 성공 시 최신 프로필 다시 읽기
        return applyPendingInvite(uid).then(function (d) {
          if (!d || !d.ok || !d.applied || my !== loadSeq) return null;
          return sb.from('profiles').select('*').eq('id', uid).maybeSingle();
        });
      })
      .then(function (re) {
        if (my !== loadSeq) return null;
        if (re && re.data) state.profile = re.data;
        // 최근 접속일 갱신 + 만료(체험/보너스) 시 0곳 · 0건 리셋 후 목록 다시 읽기
        return syncMembership().then(function () {
          if (my !== loadSeq) return null;
          return Promise.all([
            sb.from('saved_zones').select('*').order('created_at', { ascending: true }),
            sb.from('saved_items').select('*').order('created_at', { ascending: true })
          ]);
        });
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
      // 초대받은 회원의 첫 관심 구역 찜이라면 서버가 추천 인정 처리 → 프로필(인정 상태) 새로고침
      if (state.profile && state.profile.invited_by && !state.profile.referral_qualified) {
        syncMembership();
      }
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
      var x = ov.querySelector('.jp-x') || ov.querySelector('.jp-reset-btn.primary') || ov.querySelector('button');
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
  function openMe() {
    closeOverlay('authOverlay');
    renderMe();
    openOverlay('meOverlay');
    if (state.session && state.session.user && sb) {
      syncMembership().then(function () {
        var me = document.getElementById('meOverlay');
        if (me && !me.hidden) renderMe();
      });
    }
  }
  function closeAll() { closeOverlay('authOverlay'); closeOverlay('meOverlay'); closeOverlay('resetOverlay'); }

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
    var ti = tierInfo();
    if (planEl) planEl.innerHTML = '<span class="jp-tier ' + ti.key + '">' + esc(ti.label) + '</span>';
    var countsEl = document.getElementById('meCounts');
    if (countsEl) {
      countsEl.textContent = isUnlimited()
        ? '관심 구역 ' + nz + '곳 · 관심 물건 ' + ni + '건'
        : '관심 구역 ' + nz + '/' + FREE_ZONE_LIMIT + '곳 · 관심 물건 ' + ni + '/' + FREE_ITEM_LIMIT + '건';
    }
    renderInvite();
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

    // 만료 리셋 안내 모달
    var rOv = document.getElementById('resetOverlay');
    if (rOv) rOv.addEventListener('click', function (e) { if (e.target === rOv) closeOverlay('resetOverlay'); });
    var rOk = document.getElementById('resetOkBtn');
    if (rOk) rOk.addEventListener('click', function () { closeOverlay('resetOverlay'); });
    var rInv = document.getElementById('resetInviteBtn');
    if (rInv) rInv.addEventListener('click', function () { closeOverlay('resetOverlay'); openMe(); });
    // 친구 초대 링크 복사 · 공유
    var iCopy = document.getElementById('meInviteCopy');
    if (iCopy) iCopy.addEventListener('click', copyInviteLink);
    var iShare = document.getElementById('meInviteShare');
    if (iShare) iShare.addEventListener('click', shareInvite);

    // ESC: 집라인 로그인/내 정보/만료 안내 모달이 열려 있으면 그것만 닫는다 (캡처 단계에서 먼저 처리해
    // 뒤의 문의 모달·팝업·PWA 안내까지 함께 닫히지 않게 한다)
    document.addEventListener('keydown', function (e) {
      if (!(e.key === 'Escape' || e.keyCode === 27)) return;
      var rs = document.getElementById('resetOverlay'), me = document.getElementById('meOverlay'), au = document.getElementById('authOverlay');
      if (rs && !rs.hidden) { e.stopImmediatePropagation(); e.preventDefault(); closeOverlay('resetOverlay'); return; }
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
    syncMembership: syncMembership,
    applyPendingInvite: applyPendingInvite,
    copyInviteLink: copyInviteLink,
    shareInvite: shareInvite,
    showResetModal: showResetModal,
    signInWithKakao: signInWithKakao,
    signOut: signOut,
    notify: notify,
    FREE_ZONE_LIMIT_MSG: FREE_ZONE_LIMIT_MSG,
    FREE_ITEM_LIMIT_MSG: FREE_ITEM_LIMIT_MSG
  };
})();

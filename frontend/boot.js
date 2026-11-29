'use strict';
/* PayWatch frontend, part 3: sign-in (password and Google), click handling, start-up. */

/* ---------------------------------------------------------------- sign-in page */
function authView() {
  if (S.am === 'phone' || S.am === 'link') return fbView();
  const setup = S.am === 'setup', up = S.am === 'up' || setup, dark = document.documentElement.dataset.theme === 'dark';
  return `<div class="card authcard"><button class="themebtn" type="button" aria-label="Switch between day and night" title="Day / night" data-act="theme">${dark ? '☀' : '☾'}</button>
  <div class="authlogo"><img data-lg alt="PayWatch" src="assets/${dark ? 'LGD' : 'LGL'}.png"></div>
  <p class="sub" style="text-align:center;margin:0 0 6px">${setup ? 'Welcome! Create the admin account for your business' : S.invite ? 'You are invited as ' + esc(S.invite.role) : up ? 'Create your account' : 'Sign in to review invoices'}</p>
  ${config.google_client_id && !S.invite && !setup ? '<div class="gwrap" id="gbtn"></div><div class="divider">or use your email</div>' : ''}
  ${up ? '<label class="sub" for="an">Name</label><input class="in" id="an" style="width:100%" autocomplete="name">' : ''}
  <label class="sub" for="ai">Email</label><input class="in" id="ai" type="email" style="width:100%" autocomplete="email"${S.invite ? ` value="${esc(S.invite.email)}" readonly` : ''}>
  <label class="sub" for="ap">Password${up ? ' (at least 8 characters)' : ''}</label><input class="in" id="ap" type="password" style="width:100%" autocomplete="${up ? 'new-password' : 'current-password'}">
  ${up ? '<label class="sub" for="ac">Confirm password</label><input class="in" id="ac" type="password" style="width:100%" autocomplete="new-password">' : ''}
  <label class="sub"><input type="checkbox" id="ash" data-bind="showpw"> Show password</label>
  <p class="sub" id="ae" role="alert" style="color:var(--bad);min-height:18px"></p>
  <div class="row"><button class="p" id="go" data-act="auth-submit" type="button">${setup ? 'Create admin account' : up ? 'Create account' : 'Sign in'}</button></div>
  ${config.firebase && !up ? `<div class="divider">or continue with</div><div class="alts"><button type="button" class="gbt" data-act="fb-google"><svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.5 5.4 2.6 13.2l7.9 6.1C12.4 13.6 17.7 9.5 24 9.5z"/><path fill="#4285F4" d="M46.5 24.5c0-1.6-.1-3.1-.4-4.5H24v9h12.7c-.6 3-2.3 5.5-4.8 7.2l7.6 5.9c4.4-4.1 7-10.1 7-17.6z"/><path fill="#FBBC05" d="M10.5 28.7A14.5 14.5 0 0 1 9.5 24c0-1.6.3-3.2.8-4.7l-7.9-6.1A24 24 0 0 0 0 24c0 3.9.9 7.5 2.6 10.8l7.9-6.1z"/><path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.6-5.9c-2.1 1.4-4.9 2.3-8.3 2.3-6.3 0-11.6-4.1-13.5-9.8l-7.9 6.1C6.5 42.6 14.6 48 24 48z"/></svg> Continue with Google</button><button type="button" data-act="fb-mode" data-m="phone"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/></svg> Phone OTP</button><button type="button" data-act="fb-mode" data-m="link"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="m3.5 7 8.5 6 8.5-6"/></svg> Email link</button></div>` : ''}
  ${!S.invite && !setup && (up || config.allow_signup !== false) ? `<p class="sub" style="text-align:center;margin:12px 0 0">${up ? 'Already have an account?' : 'New here?'} <a href="#" data-act="auth-switch">${up ? 'Sign in' : 'Create an account'}</a></p>` : ''}
  ${config.demo_accounts && !up && location.hash === '#demo' ? `<div class="demo"><span class="sub" style="width:100%;text-align:center;margin:0">Demo accounts</span>${[['Admin', 'admin'], ['Reviewer', 'reviewer'], ['Uploader', 'uploader']].map((a) => `<button type="button" data-act="demo-fill" data-u="${a[1]}@paywatch.demo">${a[0]}</button>`).join('')}</div>` : ''}</div>`;
}

let gsiLoading = false;
function mountGoogle() {
  if (!config.google_client_id || !$('#gbtn')) return;
  const draw = () => {
    if (!window.google || !$('#gbtn')) return;
    google.accounts.id.initialize({
      client_id: config.google_client_id, ux_mode: 'popup',
      callback: async (resp) => {
        try { user = await api('/auth/google', { method: 'POST', json: { credential: resp.credential }, quiet: true }); boot(); }
        catch (e) { setAuthError(e.message); }
      },
    });
    google.accounts.id.renderButton($('#gbtn'), { theme: document.documentElement.dataset.theme === 'dark' ? 'filled_black' : 'outline', size: 'large', text: 'continue_with', width: 320 });
  };
  if (window.google && window.google.accounts) return draw();
  if (gsiLoading) return;
  gsiLoading = true;
  const s = document.createElement('script');
  s.src = 'https://accounts.google.com/gsi/client'; s.async = true; s.defer = true;
  s.onload = draw;
  s.onerror = () => { gsiLoading = false; const g = $('#gbtn'); if (g) g.innerHTML = '<span class="sub">Google sign-in is unavailable right now. Use your email below.</span>'; };
  document.head.appendChild(s);
}
const setAuthError = (m) => { const e = $('#ae'); if (e) e.textContent = m; };

async function submitAuth() {
  const setup = S.am === 'setup', up = S.am === 'up' || setup;
  const email = $('#ai').value.trim(), pw = $('#ap').value, name = up ? $('#an').value.trim() : '';
  if (!email || !pw) return setAuthError('Enter your email and password.');
  if (up) {
    if (!name) return setAuthError('Enter your name.');
    if (pw.length < 8) return setAuthError('Password must be at least 8 characters.');
    if (pw !== $('#ac').value) return setAuthError('The two passwords do not match.');
  }
  const btn = $('#go'); btn.disabled = true; setAuthError('');
  try {
    user = await api(setup ? '/auth/setup' : up ? '/auth/signup' : '/auth/login', { method: 'POST', json: up ? { name, email, password: pw, invite: S.invite ? S.invite.token : '' } : { email, password: pw }, quiet: true });
    if (S.invite) { S.invite = null; history.replaceState(null, '', location.pathname + location.search); }  // drop the one-time token from the address bar
    boot();
  } catch (e) { setAuthError(e.message); btn.disabled = false; }
}


/* ---------------------------------------------------------------- Firebase: phone OTP and email link */
function fbView() {
  const ph = S.am === 'phone', dark = document.documentElement.dataset.theme === 'dark';
  return `<div class="card authcard"><div class="authlogo"><img data-lg alt="PayWatch" src="assets/${dark ? 'LGD' : 'LGL'}.png"></div>
  <p class="sub" style="text-align:center;margin:0 0 6px">${ph ? 'Sign in with a code sent to your phone' : 'Sign in with a link sent to your email'}</p>
  ${ph ? `<label class="sub" for="fp">Phone number with country code</label><input class="in" id="fp" type="tel" style="width:100%" placeholder="+91 98765 43210" autocomplete="tel">
  <div id="fcrow" style="display:none"><label class="sub" for="fc">6-digit code</label><input class="in" id="fc" inputmode="numeric" maxlength="6" style="width:100%" autocomplete="one-time-code"></div>`
  : `<label class="sub" for="fe">Email</label><input class="in" id="fe" type="email" style="width:100%" autocomplete="email">`}
  <p class="sub" id="ae" role="alert" style="color:var(--bad);min-height:18px"></p><div id="rc" style="display:flex;justify-content:center;margin:6px 0"></div>
  <div class="row"><button class="p" id="go" data-act="${ph ? 'fb-send' : 'fb-link'}" type="button">${ph ? 'Send code' : 'Email me a link'}</button></div>
  <p class="sub" style="text-align:center;margin:12px 0 0"><a href="#" data-act="fb-mode" data-m="in">Back to sign in</a></p></div>`;
}
let fbReady = null, fbConfirm = null, fbRecaptcha = null;
function loadFirebase() {
  const V = 'https://www.gstatic.com/firebasejs/10.12.2/', add = (f) => new Promise((ok, no) => {
    const t = document.createElement('script'); t.src = V + f; t.onload = ok; t.onerror = () => no(new Error('Could not load Firebase. Check your connection.')); document.head.appendChild(t);
  });
  return fbReady || (fbReady = add('firebase-app-compat.js').then(() => add('firebase-auth-compat.js')).then(() => firebase.initializeApp(config.firebase))
    .catch((e) => { fbReady = null; throw e; }));
}
async function fbFinish(cred) {
  user = await api('/auth/firebase', { method: 'POST', json: { id_token: await cred.user.getIdToken() }, quiet: true });
  boot();
}
async function fbStep(fn) {
  const b = $('#go'); b.disabled = true; setAuthError('');
  try { await loadFirebase(); await fn(firebase.auth()); } catch (e) { setAuthError(e.message || 'Something went wrong'); if (fbRecaptcha) { fbRecaptcha.clear(); fbRecaptcha = null; } }
  b.disabled = false;
}
async function fbEmailLinkReturn() {  // user clicked the emailed link and landed back here
  await loadFirebase(); const a = firebase.auth();
  if (!a.isSignInWithEmailLink(location.href)) return false;
  let em = ''; try { em = localStorage.getItem('pw-email') || ''; } catch (e) { /* ignore */ }
  em = em || prompt('Confirm your email to finish signing in') || '';
  await fbFinish(await a.signInWithEmailLink(em, location.href));
  history.replaceState(null, '', location.pathname);
  return true;
}

/* ---------------------------------------------------------------- one click handler for the whole app */
document.addEventListener('click', async (e) => {
  const el = e.target.closest('[data-act]');
  if (!el) return;
  const act = el.dataset.act, id = el.dataset.id;
  const run = async (fn) => { try { await fn(); } catch (err) { toast(err.message, true); render(); } };
  switch (act) {
    case 'nav': return go(el.dataset.to);
    case 'open-inv': case 'nav-inv': return go('inv-' + id);
    case 'open-vendor': return go('vendor-' + id);
    case 'theme': toggleTheme(); $('#m').innerHTML = authView(); logoSet(); mountGoogle(); return;
    case 'auth-switch': e.preventDefault(); S.am = S.am === 'up' ? 'in' : 'up'; $('#m').innerHTML = authView(); logoSet(); mountGoogle(); return;
    case 'fb-mode': e.preventDefault(); S.am = el.dataset.m; $('#m').innerHTML = authView(); logoSet(); mountGoogle(); return;
    case 'fb-google': try { await loadFirebase(); await fbFinish(await firebase.auth().signInWithPopup(new firebase.auth.GoogleAuthProvider())); } catch (err) { setAuthError(err.message); } return;
    case 'fb-send': return fbStep(async (a) => {
      if ($('#fcrow').style.display === 'none') {
        fbRecaptcha = fbRecaptcha || new firebase.auth.RecaptchaVerifier('rc', { size: 'normal' });
        fbConfirm = await a.signInWithPhoneNumber($('#fp').value.replace(/[\s-]/g, ''), fbRecaptcha);
        $('#fcrow').style.display = ''; $('#go').textContent = 'Verify and sign in'; $('#fc').focus();
      } else await fbFinish(await fbConfirm.confirm($('#fc').value.trim()));
    });
    case 'fb-link': return fbStep(async (a) => {
      const em = $('#fe').value.trim(); if (!em) throw new Error('Enter your email.');
      await a.sendSignInLinkToEmail(em, { url: location.origin + location.pathname, handleCodeInApp: true });
      try { localStorage.setItem('pw-email', em); } catch (e) { /* ignore */ }
      setAuthError(''); $('#go').textContent = 'Link sent. Check your inbox'; $('#go').disabled = true; return;
    });
    case 'auth-submit': return submitAuth();
    case 'demo-fill': $('#ai').value = el.dataset.u; $('#ap').focus(); return;  // the password is in the api log, never in this file
    case 'send-invite': return run(async () => {
      const r = await api('/users/invites', { method: 'POST', json: { email: $('#ie').value.trim(), role: $('#ir').value } });
      $('#ires').innerHTML = (r.emailed ? 'Email sent. The link is also here:' : 'Email is not set up on the server, so copy this link and send it yourself:') +
        `<input class="in" readonly style="width:100%;margin-top:6px" value="${esc(r.link)}" aria-label="Invite link">`;
      $('#ie').value = '';
    });
    case 'signout': return signOut();
    case 'retry-render': return render();
    case 'filter': S.status = el.dataset.k; S.page = 1; return render();
    case 'page': S.page = Math.max(1, S.page + +el.dataset.d); return render();
    case 'pick': S.sel = +id; return render();
    case 'edit': S.editing = el.dataset.on === '1'; return render();
    case 'demo': return demo(el.dataset.p);
    case 'decide': return run(async () => {
      const r = await api(`/review/${id}/${el.dataset.do}`, { method: 'POST' });
      toast({ approve: 'Approved', 'reject-repeat': 'Rejected as a repeat', 'mark-different': 'Marked as a different invoice' }[el.dataset.do] + ': ' + (r.number || '#' + r.id));
      refreshBadges(); render();
    });
    case 'recover': return run(async () => {
      const r = await api(`/incidents/${id}/recover`, { method: 'POST' });
      toast('Recovered. ' + ((r.actions || []).join(', ') || 'Nothing needed fixing.')); render();
    });
    case 'retry': return run(async () => { await api(`/jobs/${id}/retry`, { method: 'POST' }); toast('Retried with a fresh set of attempts. It is back in the queue.'); render(); });
    case 'retry-all': return run(async () => { const r = await api('/jobs/retry-all', { method: 'POST' }); toast(r.retried ? `Retried ${r.retried} job${r.retried > 1 ? 's' : ''}. Nothing lost.` : 'No failed jobs to retry'); render(); });
    case 'verify': return run(async () => {
      const r = await api('/audit/verify');
      $('#vres').innerHTML = r.ok ? `<span class="ok">Chain intact: ${r.checked} entries checked.</span>` : `<span class="no">Chain broken at entry ${r.first_bad_id}.</span>`;
    });
    case 'ask': return ask();
    case 'tog': {
      el.classList.toggle('on'); el.setAttribute('aria-checked', el.classList.contains('on'));
      if (el.id === 'dm') { toggleTheme(); render(); }
      return;
    }
    case 'user-active': return run(async () => {
      await api(`/users/${id}/active`, { method: 'PATCH', json: { is_active: el.dataset.on !== '1' } });
      toast('User updated'); render();
    });
    case 'chpw': return run(async () => {
      await api('/auth/change-password', { method: 'POST', json: { current_password: $('#cpw').value, new_password: $('#npw').value } });
      $('#cpw').value = $('#npw').value = ''; toast('Password updated');
    });
    case 'save-fields': return run(async () => {
      const body = {};
      document.querySelectorAll('[data-field]').forEach((i) => {
        if (i.value === i.dataset.orig) return;
        body[i.dataset.field] = NUMERIC.has(i.dataset.field) ? parseFloat(i.value || '0') : i.value;
      });
      if (!Object.keys(body).length) { S.editing = false; return render(); }
      const d = await api(`/invoices/${id}/fields`, { method: 'PATCH', json: body });
      S.editing = false; toast('Saved. Checks ran again: ' + (STATUS[d.status] || d.status)); render();
    });
    case 'int-save': return run(async () => {
      const body = {};
      document.querySelectorAll('[data-int]').forEach((i) => {
        const v = i.value.trim();
        if (i.dataset.secret ? v : v !== i.dataset.orig) body[i.dataset.int] = v; // a blank secret means keep it
      });
      if (!Object.keys(body).length) return toast('Nothing changed');
      await api('/settings/integrations', { method: 'PUT', json: body });
      toast('Integrations saved'); render();
    });
    case 'int-reset': return run(async () => { await api('/settings/integrations', { method: 'PUT', json: { [el.dataset.k]: '' } }); toast('Back to the .env value'); render(); });
    case 'int-test': return run(async () => {
      const r = await api('/settings/integrations/test', { method: 'POST', json: { kind: el.dataset.kind } });
      toast(r.ok ? r.detail : 'Failed: ' + r.detail, !r.ok);
    });
    case 'save-settings': return run(async () => {
      const routes = {};
      document.querySelectorAll('[data-route]').forEach((i) => { routes[i.dataset.route] = i.value.trim(); });
      await api('/settings', { method: 'PUT', json: {
        email_intake: $('#et').classList.contains('on'), poll_seconds: +$('#pol').value, repeat_threshold: +$('#th').value,
        approval_limit: +$('#es').value, extractor: $('#ex').value, alert_routes: routes } });
      toast('Settings saved'); render();
    });
  }
});

/* typing, selects and sliders */
let debounce = null;
document.addEventListener('input', (e) => {
  const t = e.target;
  if (t.id === 'th') { $('#tv').textContent = t.value; return; }
  if (t.dataset.bind === 'showpw') { document.querySelectorAll('#ap,#ac').forEach((i) => { i.type = t.checked ? 'text' : 'password'; }); return; }
  if (t.dataset.bind === 'q') { S.q = t.value; S.page = 1; S.refocus = true; clearTimeout(debounce); debounce = setTimeout(render, 300); }
  if (t.dataset.bind === 'aq') { S.aq = t.value; S.refocusAq = true; clearTimeout(debounce); debounce = setTimeout(render, 300); }
});
document.addEventListener('change', async (e) => {
  const t = e.target;
  if (t.dataset.bind === 'sort') { S.sort = t.value; S.page = 1; render(); }
  if (t.dataset.bind === 'role') {
    try { await api(`/users/${t.dataset.id}/role`, { method: 'PATCH', json: { role: t.value } }); toast('Role updated'); } catch (err) { toast(err.message, true); }
    render();
  }
});
document.addEventListener('keydown', (e) => {
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('[role=switch]')) { e.preventDefault(); e.target.click(); }
  if (e.key === 'Enter' && e.target.matches && e.target.matches('.authcard input')) submitAuth();
});
window.addEventListener('hashchange', () => { S.editing = false; if (user) render({ anim: true }); });

/* ---------------------------------------------------------------- start-up */
async function boot() {
  try { config = await api('/auth/config', { quiet: true }); } catch (e) { config = {}; }
  if (!user && config.firebase && /[?&]oobCode=/.test(location.search)) { try { if (await fbEmailLinkReturn()) return; } catch (e) { /* show sign-in with the error below */ } }
  if (!user) { try { user = await api('/auth/me', { quiet: true }); } catch (e) { user = null; } }
  if (S.am === 'setup') S.am = 'in';
  if (!user && config.needs_setup) S.am = 'setup';  // empty system: the first visitor becomes the admin
  if (!user && location.hash.startsWith('#invite=')) {  // a registration link from an admin: the role is fixed by the invite
    const token = location.hash.slice(8);
    try { S.invite = { token, ...(await api('/auth/invite-info', { method: 'POST', json: { token }, quiet: true })) }; S.am = 'up'; S.inviteError = ''; }
    catch (e) { S.inviteError = e.message; }
  }
  if (!user) {
    clearInterval(poller);
    document.body.classList.add('noauth');
    $('#nav').innerHTML = '';
    $('#m').innerHTML = authView();
    logoSet(); mountGoogle();
    if (S.inviteError) setAuthError(S.inviteError);
    return;
  }
  document.body.classList.remove('noauth');
  buildNav(); startPolling(); refreshBadges();
  render({ anim: true });
}

(function splash() {
  const sp = $('#sp');
  const hide = () => sp.classList.add('gone');
  let seenSplash = false;
  try { seenSplash = sessionStorage.getItem('pw-splash') === '1'; sessionStorage.setItem('pw-splash', '1'); } catch (e) { /* ignore */ }
  logoSet();
  if (seenSplash) return hide();
  sp.onclick = hide;
  setTimeout(hide, reduceMotion ? 300 : 1500);
})();
boot();

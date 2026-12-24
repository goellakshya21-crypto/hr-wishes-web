'use strict';
const $ = id => document.getElementById(id);
const { url, key } = window.HR_WISHES;
const STORE = 'hr-wishes-login';
const S = { login: null, people: [], laptopOn: false };

/* ---------- small helpers ---------- */
function el(tag, text, cls) { const e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; }
let toastTimer;
function toast(text, bad) {
  $('toast').textContent = text; $('toast').className = bad ? 'bad' : ''; $('toast').hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').hidden = true, bad ? 8000 : 4000);
}
// Runs an action with its button disabled, and shows any error
async function run(button, action) {
  if (button) button.disabled = true;
  try { await action(); } catch (e) { if (!e.loggedOut) toast(e.message, true); } finally { if (button) button.disabled = false; }
}
const when = s => new Date(s).toLocaleString([], { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit',
  ...(new Date(s).getFullYear() !== new Date().getFullYear() && { year: 'numeric' }) });
const people = n => n + (n === 1 ? ' person' : ' people');
function view(name) { for (const id of ['setup', 'login', 'app']) $(id).hidden = id !== name; }

/* ---------- talking to Supabase ---------- */
async function ask(path, method, body, token) {
  let response;
  try {
    response = await fetch(url + path, { method, body: body === undefined ? undefined : JSON.stringify(body),
      headers: { apikey: key, 'Content-Type': 'application/json', Prefer: 'return=minimal', ...(token && { Authorization: 'Bearer ' + token }) } });
  } catch { throw new Error('No connection. Check your internet and try again.'); }
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { /* not JSON, so only the status counts */ }
  if (!response.ok) {
    const error = new Error((data && (data.msg || data.message || data.error_description)) || 'Something went wrong. Please try again.');
    error.status = response.status;
    throw error;
  }
  return data;
}

function readLogin() {
  try { return JSON.parse(localStorage.getItem(STORE) || sessionStorage.getItem(STORE)); } catch { return null; }
}
function keepLogin(reply, remember) {
  S.login = { access: reply.access_token, refresh: reply.refresh_token, until: Date.now() + reply.expires_in * 1000, email: reply.user.email, remember };
  forgetLogin();
  (remember ? localStorage : sessionStorage).setItem(STORE, JSON.stringify(S.login));
}
function forgetLogin() { localStorage.removeItem(STORE); sessionStorage.removeItem(STORE); }

let renewing = null;
async function renew() {
  const saved = readLogin();
  if (saved && saved.until > S.login.until) { S.login = saved; return; }  // another tab has just done it
  try { keepLogin(await ask('/auth/v1/token?grant_type=refresh_token', 'POST', { refresh_token: S.login.refresh }), S.login.remember); }
  catch (e) { if (e.status >= 400 && e.status < 500 && e.status !== 429) throw loggedOut(); throw e; }
}
async function token() {
  if (!S.login) throw loggedOut();
  if (S.login.until < Date.now() + 60000) await (renewing ||= renew().finally(() => renewing = null));
  return S.login.access;
}
function loggedOut(text = 'Please log in again.') {
  forgetLogin(); S.login = null; showLogin(text);
  return Object.assign(new Error(text), { loggedOut: true });
}
async function data(path, method = 'GET', body) {
  try { return await ask('/rest/v1/' + path, method, body, await token()); }
  catch (e) { throw e.status === 401 ? loggedOut() : e; }
}

/* ---------- login page ---------- */
function showLogin(text) {
  view('login'); $('password').value = '';
  $('login-error').hidden = !text; $('login-error').textContent = text || '';
  ($('email').value ? $('password') : $('email')).focus();
}
$('peek').onclick = () => {
  const show = $('password').type === 'password';
  $('password').type = show ? 'text' : 'password';
  $('peek').textContent = show ? 'Hide' : 'Show'; $('peek').setAttribute('aria-pressed', show); $('peek').setAttribute('aria-label', show ? 'Hide password' : 'Show password');
};
$('login-form').onsubmit = async e => {
  e.preventDefault();
  $('login-button').disabled = true; $('login-button').textContent = 'Logging in…'; $('login-error').hidden = true;
  try {
    keepLogin(await ask('/auth/v1/token?grant_type=password', 'POST', { email: $('email').value.trim(), password: $('password').value }), $('remember').checked);
    if ($('password').type === 'text') $('peek').click();
    await enter();
  } catch (error) {
    if (!error.loggedOut) showLogin(/not confirmed/i.test(error.message) ? 'This login is not confirmed yet. Ask the person who runs HR Wishes.'
      : error.status === 400 ? 'The email or password is not right.'
      : error.status === 429 ? 'Too many tries. Wait a few minutes and try again.' : error.message);
  } finally { $('login-button').disabled = false; $('login-button').textContent = 'Log in'; }
};
$('log-out').onclick = () => run($('log-out'), async () => {
  const access = S.login && S.login.access;
  loggedOut('');
  $('form').reset(); $('mails').replaceChildren(); $('people').replaceChildren();
  if (access) await ask('/auth/v1/logout?scope=local', 'POST', {}, access).catch(() => {});
});

$('show-password').onclick = () => { $('password-user').value = S.login.email; $('password-form').hidden = false; $('old-password').focus(); };
$('hide-password').onclick = () => { $('password-form').reset(); $('password-form').hidden = true; };
$('password-form').onsubmit = e => { e.preventDefault(); run($('save-password'), async () => {
  if ($('new-password').value !== $('repeat-password').value) throw new Error('The two passwords are not the same.');
  const old = $('old-password').value;
  let fresh;
  try { fresh = await ask('/auth/v1/token?grant_type=password', 'POST', { email: S.login.email, password: old }); }
  catch (error) { throw error.status === 400 ? new Error('Your current password is not right.') : error; }
  keepLogin(fresh, S.login.remember);
  await ask('/auth/v1/user', 'PUT', { password: $('new-password').value, current_password: old }, S.login.access);
  $('hide-password').click(); toast('Your password has been changed.');
}); };

/* ---------- the page itself ---------- */
async function enter() {
  const role = await data('rpc/my_role', 'POST', {});
  if (role !== 'sender') throw loggedOut(role === 'laptop' ? 'This login is only for the laptop.' : 'This login has no access yet. Ask the person who runs HR Wishes.');
  $('who').textContent = S.login.email;
  await loadPeople();
  view('app');
  await loadMails();
}

async function loadPeople() {
  S.people = [];
  for (let page; !page || page.length;) {  // Supabase returns long lists in parts
    page = await data(`people?select=employee_id,name,department&order=name,employee_id&limit=1000&offset=${S.people.length}`);
    S.people.push(...page);
  }
  const option = (value, text) => { const o = el('option', text); o.value = value; return o; };
  const departments = [...new Set(S.people.map(p => p.department))].filter(Boolean).sort();
  $('to').replaceChildren(option('', 'Choose who gets it…'), option('all', `Everyone (${S.people.length})`),
    ...departments.map(d => option('dept:' + d, d + ' department')), option('pick', 'Choose people…'));
  const names = {};
  for (const p of S.people) names[p.name] = (names[p.name] || 0) + 1;
  $('people').replaceChildren(...S.people.map(p => {
    const l = el('label', '', 'check'), c = el('input'); c.type = 'checkbox'; c.value = p.employee_id;
    l.append(c, p.name + (p.department ? ` (${p.department})` : '') + (names[p.name] > 1 ? `, ID ${p.employee_id}` : '')); return l;
  }));
  $('people').hidden = true;
}
$('to').onchange = () => $('people').hidden = $('to').value !== 'pick';

const STANDARD = ' Leave the subject and message empty to use the standard text.';
const KINDS = {  // [name in the list of mails, explanation]
  message: ['', ''],
  birthday: ['Birthday wish', 'Comes with a birthday picture.' + STANDARD],
  anniversary: ['Work anniversary wish', 'Comes with an anniversary picture and the number of years.' + STANDARD],
  festival: ['Festival greeting', 'Comes with a festive picture. Write the greeting yourself, for example "Happy Diwali".'],
};
const hasStandardText = kind => kind === 'birthday' || kind === 'anniversary';
function drawKind() {
  $('kind-help').textContent = KINDS[$('kind').value][1];
  $('subject').required = $('message').required = !hasStandardText($('kind').value);
}
$('kind').onchange = drawKind;
$('form').onreset = () => setTimeout(drawKind);  // the fields change just after this event
function chosen() {
  const to = $('to').value;
  if (!to) return [];
  if (to === 'pick') return [...document.querySelectorAll('#people input:checked')].map(c => c.value);
  return S.people.filter(p => to === 'all' || p.department === to.slice(5)).map(p => p.employee_id);
}

const submit = later => run(later ? $('schedule') : $('send'), async () => {
  if (!$('form').reportValidity()) return;
  const recipients = chosen(), kind = $('kind').value, mail = { recipients, kind, subject: $('subject').value.trim(), message: $('message').value.trim() };
  if (!recipients.length) throw new Error('Choose who to send it to.');
  if (!hasStandardText(kind) && !(mail.subject && mail.message)) throw new Error('Please fill in both the subject and the message.');
  if (later) {
    if (!$('at').value) throw new Error('Choose a date and time.');
    if (new Date($('at').value) <= new Date()) throw new Error('Choose a time in the future.');
    mail.send_at = new Date($('at').value).toISOString();
  }
  if (!confirm(`${later ? 'Schedule' : 'Send'} this mail for ${people(recipients.length)}?`)) return;
  await data('mails', 'POST', mail);
  $('form').reset(); $('people').hidden = true;
  toast(later ? 'Scheduled for ' + when(mail.send_at) : S.laptopOn ? 'On its way' : 'Saved. It goes out when the laptop is on.');
  await loadMails();
});
$('form').onsubmit = e => { e.preventDefault(); submit(false); };
$('schedule').onclick = () => submit(true);

function drawLaptop(laptop) {
  const seen = laptop && laptop.last_seen && new Date(laptop.last_seen);
  S.laptopOn = !!seen && Date.now() - seen < 3 * 60000;
  $('laptop').className = S.laptopOn ? 'laptop on' : 'laptop';
  $('laptop').textContent = S.laptopOn ? 'The laptop is on. Mails go out within a minute.'
    : seen ? `The laptop is off (last seen ${when(seen)}). Mails wait and go out when it is on again.` : 'The laptop has not connected yet, so mails will wait.';
  $('test-mode').hidden = !(laptop && laptop.test_mode);
}
function statusText(m) {
  const count = m.sent < m.total ? `${m.sent} of ${m.total}` : people(m.sent);
  const text = {
    waiting: new Date(m.send_at) > new Date() ? 'Scheduled for ' + when(m.send_at) : S.laptopOn ? 'Going out now' : 'Waiting for the laptop',
    sending: `Sending (${m.sent} of ${m.total})`, sent: 'Sent to ' + count, failed: `Stopped after ${m.sent} of ${m.total}`,
    missed: 'Not sent, the laptop was off for too long', cancelled: m.sent ? 'Cancelled after ' + count : 'Cancelled',
  }[m.status];
  return m.note ? `${text}. ${m.note}` : text;
}
async function loadMails() {
  const [mails, laptop] = await Promise.all([data('mails?select=*&order=created_at.desc&limit=100'), data('laptop?select=last_seen,test_mode')]);
  drawLaptop(laptop[0]);
  const names = Object.fromEntries(S.people.map(p => [p.employee_id, p.name]));
  $('mails').replaceChildren(...mails.map(m => {
    const box = el('div', '', 'mail'), bar = el('div', '', 'bar');
    const kind = (KINDS[m.kind] || KINDS.message)[0], title = m.subject || kind;
    const first = m.recipients.slice(0, 3).map(id => names[id] || id).join(', ');
    const button = (text, path, question) => { const b = el('button', text); b.type = 'button'; bar.append(b); b.onclick = () => run(b, async () => {
      if (question && !confirm(question)) return;
      try { await data('rpc/' + path, 'POST', { mail_id: m.id }); } finally { await loadMails(); }
    }); };
    if (m.status === 'failed' || m.status === 'missed') button('Send again', 'send_again', `Send "${title}" to everyone who has not had it yet?`);
    if (['waiting', 'failed', 'missed'].includes(m.status)) button('Cancel', 'cancel_mail');
    box.append(el('strong', title), el('small', (m.subject && kind ? kind + ' to ' : 'To ') + first + (m.recipients.length > 3 ? ` and ${m.recipients.length - 3} more` : '')),
      el('div', statusText(m), 'status ' + m.status), el('small', `${when(m.created_at)} by ${m.created_by_email}`));
    if (bar.children.length) box.append(bar);
    return box;
  }));
  if (!mails.length) $('mails').append(el('p', 'Nothing yet.', 'soft'));
}
setInterval(() => { if (!$('app').hidden && !document.hidden) loadMails().catch(() => {}); }, 15000);

/* ---------- start ---------- */
(async () => {
  if (!url || !key) return view('setup');
  S.login = readLogin();
  if (!S.login) return showLogin();
  $('email').value = S.login.email;
  try { await enter(); } catch (e) { if (!e.loggedOut) showLogin(e.message); }
})();

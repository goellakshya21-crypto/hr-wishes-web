'use strict';
const $ = id => document.getElementById(id);
const { url, key } = window.HR_WISHES;
const STORE = 'hr-wishes-login';
const S = { login: null, id: '', boxes: {}, people: [], owner: false, on: false, auto: '', page: 'today',
  editing: null, typed: false, ready: '' };  // the form on New mail: the scheduled mail that is being changed, whether someone typed something, and the ready-made text

/* ---------- small helpers ---------- */
function el(tag, text, cls) { const e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; }
const option = (value, text) => { const o = el('option', text); o.value = value; return o; };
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
const clock = time => new Date('2000-01-01T' + time).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
const fieldTime = at => new Date(at - at.getTimezoneOffset() * 60000).toISOString().slice(0, 16);  // YYYY-MM-DDTHH:MM, for a field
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
  forgetLogin(); S.login = null; clearStaff(); clearSettings(); showLogin(text);
  return Object.assign(new Error(text), { loggedOut: true });
}
async function data(path, method = 'GET', body) {
  try { return await ask('/rest/v1/' + path, method, body, await token()); }
  catch (e) { throw e.status === 401 ? loggedOut() : e; }
}

// Wakes up the program behind the website, so nobody waits for the next full minute. Done when it has done its work.
async function wake() {
  try { await fetch('/api/run', { method: 'POST', headers: { Authorization: 'Bearer ' + await token() } }); } catch { /* the timer does it within a minute */ }
  if (S.login) await loadStatus().catch(() => {});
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
  loggedOut(''); T.typed = false;
  $('form').reset(); closeWish(); $('day').value = '';
  for (const id of ['mails', 'people', 'day-list', 'next', 'upcoming-rows']) $(id).replaceChildren();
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
const mailCC = ccPicker($('cc'), 'cc-who'), wishCC = ccPicker($('w-cc'), 'w-cc-who');
async function enter() {
  const role = await data('rpc/my_role', 'POST', {});
  if (role !== 'sender') throw loggedOut(['laptop', 'server'].includes(role) ? 'This login is only for the program itself.' : 'This login has no access yet. Ask the person who runs HR Wishes.');
  $('who').textContent = S.login.email;
  S.id = await data('rpc/sender_id', 'POST', {});
  S.owner = await data('rpc/is_owner', 'POST', {}); $('tab-settings').hidden = !S.owner;
  await loadPeople();
  view('app');
  await show('today');
}

const PAGES = { today: loadDay, upcoming: loadUpcoming, mail: loadMails, staff: () => loadStaff(), templates: () => loadTexts(), settings: () => loadSettings() };
async function show(page) {
  if (S.page === 'settings' && page !== 'settings') { if (!mayLeaveSettings()) return; E.typed = false; }
  S.page = page;
  for (const p in PAGES) { $(p).hidden = p !== page; $('tab-' + p).setAttribute('aria-current', p === page ? 'page' : 'false'); }
  if ((page === 'mail' && !S.typed) || (page === 'today' && !S.people.length)) await loadPeople();  // the list may have been changed on People
  await refresh();
}
for (const p in PAGES) $('tab-' + p).onclick = () => run(null, () => show(p));
async function loadStatus() {
  const [[now], boxes] = await Promise.all([data('laptop?select=last_seen,test_mode,auto_at,mailbox,problem'), data('mailboxes?select=user_id,address,connected,problem')]);
  S.boxes = Object.fromEntries(boxes.map(b => [b.user_id, b])); drawStatus(now);
}
async function refresh(byItself) {
  await loadStatus();
  if (!(byItself && ['staff', 'templates', 'settings'].includes(S.page))) await PAGES[S.page]();  // those are only read when someone opens them
}

async function loadPeople() {
  S.people = [];
  for (let page; !page || page.length;) {  // Supabase returns long lists in parts
    page = await data(`people?select=employee_id,name,department&order=name,employee_id&limit=1000&offset=${S.people.length}`);
    S.people.push(...page);
  }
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
  mailCC.fill(S.people); wishCC.fill(S.people);
}

const KINDS = {  // [name in the list of mails, explanation]
  message: ['', ''],
  birthday: ['Birthday wish', 'Comes with the birthday card, with each person\'s name on it.'],
  anniversary: ['Work anniversary wish', 'Comes with an anniversary picture.'],
  festival: ['Festival greeting', 'Comes with a festive picture.'],
};

/* ---------- ready-made texts, from texts.js: [name, subject, message] ---------- */
const readyTexts = () => window.READY_TEXTS[$('kind').value] || [];
const hasText = () => !!($('subject').value.trim() || $('message').value.trim());
const findText = texts => texts.findIndex(t => t[1] === $('subject').value.trim() && t[2] === $('message').value.trim());
const isOwnText = () => hasText() && findText(Object.values(window.READY_TEXTS).flat()) < 0;  // so it would be a pity to lose it
function fillText(choice) {
  const text = readyTexts()[choice];  // none for "write my own"
  S.ready = $('ready').value = choice;
  $('subject').value = text ? text[1] : ''; $('message').value = text ? text[2] : '';
  drawForm(); noteFestival().catch(() => {});
}
// The list for this type of mail, showing the text that is in the form
function listTexts() {
  const texts = readyTexts(), festival = $('kind').value === 'festival', found = findText(texts);
  $('ready-label').textContent = festival ? 'Festival' : 'Ready-made text';
  $('ready').replaceChildren(...(festival ? [option('', 'Choose the festival…')] : []), ...texts.map((t, i) => option(String(i), t[0])),
    option('own', festival ? 'Another festival, write my own' : 'Write my own'));
  S.ready = $('ready').value = found >= 0 ? String(found) : festival && !hasText() ? '' : 'own';
  drawForm(); noteFestival().catch(() => {});
}
$('kind').onchange = () => {
  const own = isOwnText(), first = { message: 'own', festival: '' }[$('kind').value] ?? '0';
  listTexts();
  if (!own || (first === '0' && confirm('Replace the text in the form with the ready-made one?'))) fillText(first);
};
$('ready').onchange = () => {
  const choice = $('ready').value;
  if (isOwnText() && !confirm(choice === 'own' ? 'Delete the text you have changed?' : 'Replace the text you have changed with the ready-made one?')) $('ready').value = S.ready;
  else fillText(choice);
};
$('clear-text').onclick = () => { if (isOwnText() && !confirm('Delete the text you have changed?')) return; fillText('own'); $('subject').focus(); };
// The festivals on Settings go out to everyone by themselves, so say so before someone sends a second mail
async function noteFestival() {
  $('ready-note').textContent = '';
  const name = $('kind').value === 'festival' && (readyTexts()[S.ready] || [])[0];
  if (!name) return;
  const [wish] = (await data(`wishes?select=*&occasion=eq.${encodeURIComponent('festival: ' + name)}&day=gte.${localDate()}&order=day&limit=1`)).map(expected);
  if (!wish || !(wish.status === 'scheduled' || (wish.status === 'ready' && S.auto)) || (readyTexts()[S.ready] || [])[0] !== name) return;
  const goesOut = wish.status === 'scheduled' ? fieldTime(new Date(wish.send_at)).slice(0, 10) : wish.day;
  $('ready-note').textContent = `Everyone already gets a ${name} mail on ${dayName(goesOut, { day: 'numeric', month: 'long' })} by itself. To change that one, open it on Upcoming. A mail from here is an extra one.`;
}
function drawForm() {
  $('form-title').textContent = S.editing ? 'Edit mail' : 'New mail';
  $('at-label').textContent = S.editing ? 'Goes out at' : 'Time, if you want to schedule it';
  $('main-button').textContent = S.editing ? 'Save changes' : 'Send now';
  $('other-button').textContent = S.editing ? 'Send now' : 'Schedule';
  $('stop-editing').hidden = !S.editing;
  $('people').hidden = $('to').value !== 'pick';
  $('kind-help').textContent = KINDS[$('kind').value][1];
  $('ready-box').hidden = $('clear-text').hidden = !readyTexts().length;
  $('clear-text').disabled = !hasText();
  const marks = ['[name]', '[years]'].filter(m => ($('subject').value + $('message').value).includes(m));
  $('marks').textContent = marks.length ? `${marks.join(' and ')} ${marks.length > 1 ? 'are' : 'is'} filled in for each person.` : '';
}
$('to').onchange = drawForm;
$('form').oninput = () => { S.typed = true; drawForm(); };
$('form').onreset = () => { S.editing = null; S.typed = false; mailCC.set([]); setTimeout(listTexts); };  // the fields change just after this event
const group = to => S.people.filter(p => to === 'all' || p.department === to.slice(5)).map(p => p.employee_id);
function chosen() {
  const to = $('to').value;
  if (!to) return [];
  if (to === 'pick') return [...document.querySelectorAll('#people input:checked')].map(c => c.value);
  return group(to);
}

async function edit(m) {
  if (S.typed && !confirm('Replace what you have typed in the form?')) return;
  await loadPeople();  // the list may have changed since this page was opened
  $('form').reset();
  S.editing = m;
  const ids = new Set(S.people.map(p => p.employee_id).filter(id => m.recipients.includes(id))), gone = new Set(m.recipients).size - ids.size;
  const matches = to => { const all = group(to); return all.length === ids.size && all.every(id => ids.has(id)); };
  $('to').value = [...$('to').options].map(o => o.value).find(v => v && v !== 'pick' && matches(v)) || 'pick';
  for (const c of document.querySelectorAll('#people input')) c.checked = ids.has(c.value);
  mailCC.set(m.cc);
  $('kind').value = m.kind; $('subject').value = m.subject; $('message').value = m.message;
  const at = new Date(m.send_at);
  $('at').value = at > new Date() ? fieldTime(at) : '';
  if (!hasText() && m.kind !== 'festival') fillText('0');  // written before there were ready-made texts, for the standard one
  listTexts(); $('form').scrollIntoView(); $('subject').focus({ preventScroll: true });
  if (gone) toast(people(gone) + ' no longer in the employee list, so left out of this mail.');
}
$('stop-editing').onclick = () => { if (!S.typed || confirm('Stop without saving your changes?')) $('form').reset(); };

const submit = (button, later) => run(button, async () => {
  if (!$('form').reportValidity()) return;
  const recipients = chosen(), kind = $('kind').value, mail = { recipients, kind, cc: mailCC.get(), subject: $('subject').value.trim(), message: $('message').value.trim() };
  if (!recipients.length) throw new Error('Choose who to send it to.');
  mailCC.check(recipients);
  if (!(mail.subject && mail.message)) throw new Error('Please fill in both the subject and the message.');
  const from = myMailbox();
  if (later) {
    if (!$('at').value) throw new Error('Choose a date and time.');
    if (new Date($('at').value) <= new Date()) throw new Error('Choose a time in the future.');
    mail.send_at = new Date($('at').value).toISOString();
  }
  const old = S.editing, who = people(recipients.length) + ccQuestion(mail.cc, S.people, recipients);
  if (!confirm(old && later ? `Save your changes? This mail goes out on ${when(mail.send_at)} to ${who}, from ${from}.`
    : `${later ? 'Schedule' : 'Send'} this mail for ${who}, from ${from}?`)) return;
  if (old) {
    try {
      await data('rpc/edit_mail', 'POST', { mail_id: old.id, last_edit: old.edited_at, new_kind: kind, new_recipients: recipients,
        new_subject: mail.subject, new_message: mail.message, new_send_at: mail.send_at || null, new_cc: mail.cc });
    } catch (e) { loadMails().catch(() => {}); throw e; }  // the text stays in the form
  } else await data('mails', 'POST', mail);
  $('form').reset();
  toast(later ? (old ? 'Saved. Scheduled for ' : 'Scheduled for ') + when(mail.send_at) : S.on ? 'On its way' : 'Saved. It goes out as soon as sending works.');
  wake().then(() => S.page === 'mail' && S.login && loadMails()).catch(() => {});
  await loadMails();
});
$('form').onsubmit = e => { e.preventDefault(); submit($('main-button'), !!S.editing); };
$('other-button').onclick = () => submit($('other-button'), !S.editing);

/* ---------- everyone sends from their own mailbox ---------- */
function myMailbox() {  // its address, for the question before a mail goes out
  const mine = S.boxes[S.id];
  if (!(mine && mine.connected)) throw new Error(`Connect your mailbox first: press "${$('my-mailbox').textContent}" at the top.`);
  return mine.address;
}
// Microsoft's own page opens, and it sends the person back to here
$('my-mailbox').onclick = () => run($('my-mailbox'), async () => {
  const reply = await fetch('/api/connect', { method: 'POST', headers: { Authorization: 'Bearer ' + await token() } });
  const found = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(found.error || 'This did not work. Try again in a minute.');
  location.assign(found.address);
});
const CONNECTED = {
  stopped: 'Your mailbox was not connected, because the sign-in was cancelled.', again: 'That took too long or was opened twice. Try again.',
  approval: 'Microsoft wants your IT to approve the app first. Ask them to click "Grant admin consent" for it.',
  key: 'Microsoft does not accept the app\'s key. Ask IT to check it.', failed: 'Microsoft did not connect your mailbox. Try again in a few minutes.',
};
async function backFromMicrosoft() {
  const word = new URLSearchParams(location.search).get('mailbox');
  if (!word) return;
  history.replaceState(null, '', location.pathname);
  if (word === 'connected' && S.login) { toast(`Connected. What you send now goes out from ${myMailbox()}.`); await wake(); }
  else if (CONNECTED[word]) toast(CONNECTED[word], true);
}

function drawStatus(now) {
  const seen = now.last_seen && new Date(now.last_seen), works = !!seen && Date.now() - seen < 4 * 60000;
  const mine = S.boxes[S.id], ok = !!mine && mine.connected;
  S.on = works && ok;
  $('state').className = S.on ? 'state on' : 'state';
  $('state').textContent = S.on ? `Sending works. Your mails go ${now.test_mode ? 'out' : 'to the employees'} within a minute, from ${mine.address}.`
    : !works ? (seen ? `Sending has stopped (last seen ${when(seen)}). Mails wait and go out when it works again.` : 'Sending is not set up yet, so mails will wait.')
    : mine ? `Your mailbox ${mine.address} has to be connected again before you can send.` : 'Connect your mailbox once, so that your mails go out from your own address.';
  $('my-mailbox').hidden = false; $('my-mailbox').className = ok ? 'small' : 'main';
  $('my-mailbox').textContent = ok ? 'Change mailbox' : mine ? 'Connect again' : 'Connect my mailbox';
  const problems = [now.problem, mine && !(now.problem || '').includes(mine.problem) && mine.problem].filter(Boolean).join(' ');
  $('problem').hidden = !problems; $('problem').textContent = problems;
  S.auto = now.auto_at;
  $('auto-note').textContent = S.auto ? `Each day's wishes go out by themselves at ${clock(S.auto)}${now.mailbox ? ', from ' + now.mailbox : ''}. You can change or cancel one before that.`
    : 'Automatic wishes are off, so someone has to click Send now or Schedule.';
}
function statusText(m) {
  const count = m.sent < m.total ? `${m.sent} of ${m.total}` : people(m.sent);
  const text = {
    waiting: new Date(m.send_at) > new Date() ? 'Scheduled for ' + when(m.send_at) : S.on ? 'Going out now' : 'Waiting',
    sending: `Sending (${m.sent} of ${m.total})`, sent: 'Sent to ' + count, failed: `Stopped after ${m.sent} of ${m.total}`,
    missed: 'Not sent in time', cancelled: m.sent ? 'Cancelled after ' + count : 'Cancelled',
  }[m.status];
  return m.note ? `${text}. ${m.note}` : text;
}
// The subject as people read it: with the name when it goes to one person, and without it when it goes to more
function subjectFor(m, names) {
  const name = m.recipients.length === 1 && names[m.recipients[0]];
  return name ? m.subject.replaceAll('[name]', name) : m.subject.replace(/,?\s*\[name\]/g, '').replace(/^[\s,:!-]+/, '');
}
async function loadMails() {
  const mails = await data('mails?select=*&order=created_at.desc&limit=100');
  const names = Object.fromEntries(S.people.map(p => [p.employee_id, p.name]));
  $('mails').replaceChildren(...mails.map(m => {
    const box = el('div', '', 'mail'), bar = el('div', '', 'bar');
    const kind = (KINDS[m.kind] || KINDS.message)[0], title = subjectFor(m, names) || kind;
    const first = m.recipients.slice(0, 3).map(id => names[id] || id).join(', ');
    const button = (text, path, question) => { const b = el('button', text); b.type = 'button'; bar.append(b); b.onclick = () => run(b, async () => {
      if (path === 'send_again') myMailbox();
      if (question && !confirm(question)) return;
      try {
        await data('rpc/' + path, 'POST', { mail_id: m.id });
        if (path === 'send_again') wake().then(() => S.page === 'mail' && S.login && loadMails()).catch(() => {});
        if (S.editing && S.editing.id === m.id) $('form').reset();
      } finally { await loadMails(); }
    }); };
    if (m.status === 'waiting' && !m.taken_by) { const b = el('button', 'Edit'); b.type = 'button'; b.onclick = () => run(b, () => edit(m)); bar.append(b); }
    if (m.status === 'failed' || m.status === 'missed') button('Send again', 'send_again', `Send "${title}" to everyone who has not had it yet?`);
    if (['waiting', 'failed', 'missed'].includes(m.status)) button('Cancel', 'cancel_mail');
    box.append(el('strong', title), el('small', (m.subject && kind ? kind + ' to ' : 'To ') + first + (m.recipients.length > 3 ? ` and ${m.recipients.length - 3} more` : '') + (m.cc.length ? '. CC: ' + ccText(m.cc, S.people) : '')),
      el('div', statusText(m), 'status ' + m.status), el('small', `${when(m.created_at)} by ${m.created_by_email}`
        + (m.edited_at ? `, changed ${when(m.edited_at)} by ${m.edited_by_email}` : '')
        + (S.boxes[m.from_user] && !['sent', 'cancelled'].includes(m.status) ? `. Goes out from ${S.boxes[m.from_user].address}` : '')));
    if (bar.children.length) box.append(bar);
    return box;
  }));
  if (!mails.length) $('mails').append(el('p', 'Nothing yet.', 'soft'));
}

/* ---------- People, Templates and Settings: each action is passed on to the program behind the website ---------- */
window.MAX_FILE_MB = 4;
async function api(path, body = {}) {
  const id = crypto.randomUUID(), row = 'laptop_requests?id=eq.' + id;
  $('working').hidden = false;
  try {
    await data('laptop_requests', 'POST', { id, action: path.replace('/api/', ''), body });
    wake();
    for (const end = Date.now() + 90000; Date.now() < end;) {
      await new Promise(done => setTimeout(done, 700));
      let found = [];
      try { found = await data(row + '&select=answer'); } catch (e) { if (e.loggedOut) throw e; }  // a short break in the connection
      if (!found.length || !found[0].answer) continue;
      data(row, 'DELETE').catch(() => {});
      if (found[0].answer.error) throw new Error(found[0].answer.error);
      return found[0].answer.data;
    }
    await data(row + '&taken=is.false', 'DELETE');
    throw new Error((await data(row + '&select=taken')).length ? 'This took too long, so it is not certain that it was saved. Open the page again to check.'
      : 'There was no answer, so nothing was changed. Try again in a minute.');
  } finally { $('working').hidden = true; }
}

/* ---------- Today and Upcoming ---------- */
const MOVE = 30;  // how many days after its own day a wish can go out
const W = { rows: [], current: null, typed: false, isToday: true, day: '' };  // current: the wish in the form, as it was when it was opened
const localDate = (plus = 0) => { const d = new Date(); d.setDate(d.getDate() + plus); return d.toLocaleDateString('en-CA'); };  // YYYY-MM-DD
const dayName = (day, style) => new Date(day + 'T00:00').toLocaleDateString([], style);
const label = s => s === 'anniversary' ? 'Work anniversary' : s[0].toUpperCase() + s.slice(1);
const isPast = at => new Date(at) <= new Date();
const canSend = w => ['ready', 'cancelled', 'failed'].includes(w.status);

// A wish as it will be once the program has done what someone asked for
function expected(w) {
  if (!w.request) return w;
  const { action, ...asked } = w.request;  // asked: subject, message, cc and send_at, if there are any
  return { ...w, note: '', ...asked, pending: true, status: { schedule: 'scheduled', send: 'scheduled', skip: 'skipped', cancel: 'cancelled', unskip: 'ready' }[action] };
}
function wishStatus(w) {
  if (w.status === 'scheduled' && isPast(w.send_at)) return S.on ? 'Going out now' : 'Waiting';
  const text = { ready: S.auto && w.day > localDate() ? 'Automatic at ' + clock(S.auto) : 'Ready', scheduled: 'Scheduled for ' + when(w.send_at),
    sent: 'Sent ' + when(w.send_at), cancelled: 'Cancelled', skipped: 'Skipped', failed: 'Not sent' }[w.status];
  return text + (w.pending ? ' (saving)' : '');
}
const statusCell = (tag, w) => el(tag, wishStatus(w), 'status ' + w.status);

async function loadDay() {
  if (!$('day').value || (W.isToday && !W.typed)) $('day').value = localDate();
  const day = $('day').value;
  $('day').min = localDate(-3); $('day').max = localDate(89);
  const from = new Date(day + 'T00:00'), to = new Date(day + 'T24:00');  // also those of another day that were moved to this one
  const rows = (await data(`wishes?select=*&or=(day.eq.${day},and(status.eq.scheduled,send_at.gte.${from.toISOString()},send_at.lt.${to.toISOString()}))&order=occasion,name,key`)).map(expected);
  const next = !rows.length && day === localDate() ? await data(`wishes?select=*&day=gt.${day}&status=in.(ready,scheduled)&order=day,occasion,name,key&limit=5`) : [];
  if (day !== $('day').value) return;  // another day was chosen in the meantime
  W.rows = rows; W.day = day;
  $('day-title').textContent = (day === localDate() ? 'Today, ' : '') + dayName(day, { weekday: 'long', day: 'numeric', month: 'long' });
  const same = W.current && rows.find(w => w.key === W.current.key);
  if (!(same && W.typed)) openWish(same || rows.find(canSend) || rows[0]);  // never while someone is typing
  drawDay(); drawNext(next.map(expected));
  clearTimeout(W.timer);
  if (rows.some(w => w.pending || (S.on && w.status === 'scheduled' && isPast(w.send_at))))
    W.timer = setTimeout(() => { if (S.login && S.page === 'today') loadDay().catch(() => {}); }, 3000);
}
// On a day without wishes the first page shows what is coming up
function drawNext(rows) {
  $('next').hidden = !rows.length;
  $('next').replaceChildren(el('h3', 'Coming up'), ...rows.map(w => {
    const b = el('button', '', 'item'), who = el('span'); b.type = 'button'; b.onclick = () => goTo(w);
    who.append(el('strong', w.name), el('small', label(w.occasion) + (w.department ? ', ' + w.department : '')));
    b.append(who, el('span', dayName(w.day, { weekday: 'short', day: 'numeric', month: 'short' }), 'status')); return b;
  }));
}
function goTo(w) {  // opens a wish on its own day
  if (!mayLeave()) return;
  W.isToday = w.day === localDate(); W.typed = false; W.current = w; $('day').value = w.day; $('w-at').value = '';
  run(null, () => show('today'));
}
function openWish(w) {
  const other = !w || !W.current || W.current.key !== w.key;
  W.current = w; W.typed = false;
  if (!w) return;
  for (const f of ['subject', 'message']) if ($('w-' + f).value !== w[f]) $('w-' + f).value = w[f];
  wishCC.set(w.cc || [], !other);
  if (w.status === 'scheduled') $('w-at').value = fieldTime(new Date(w.send_at));
  else if (other || !$('w-at').value) $('w-at').value = w.day > localDate() ? `${w.day}T${S.auto || '09:00'}` : fieldTime(new Date(Date.now() + 3600000)).slice(0, 14) + '00';
}
function closeWish() {
  clearTimeout(W.timer); W.rows = []; W.current = null; W.typed = false; W.isToday = true;
  $('wish').hidden = true; $('wish').reset(); wishCC.set([]); $('w-title').textContent = $('w-status').textContent = '';
}
const mayLeave = () => !W.typed || confirm('Leave this wish without saving your changes?');
$('wish').oninput = () => { W.typed = true; noteDay(); };
$('wish').onsubmit = e => e.preventDefault();
$('day').onchange = () => {
  if (!mayLeave()) { $('day').value = W.day; return; }
  W.typed = false; W.isToday = $('day').value === localDate(); run(null, loadDay);
};

function drawDay() {
  const w = W.current, later = $('day').value > localDate(), ready = W.rows.filter(r => r.status === 'ready').length;
  $('send-all').hidden = ready < 2; $('send-all').textContent = `${later ? 'Schedule' : 'Send'} all ${ready}`;
  $('day-list').replaceChildren(...W.rows.map(r => {
    const b = el('button', '', 'item'), who = el('span');
    who.append(el('strong', r.name), el('small', label(r.occasion) + (r.department ? ', ' + r.department : '') + (r.day === W.day ? '' : ', for ' + dayName(r.day, { day: 'numeric', month: 'long' }))));
    b.append(who, statusCell('span', r)); b.type = 'button'; b.setAttribute('aria-current', !!w && r.key === w.key);
    b.onclick = () => { if (mayLeave()) { openWish(r); drawDay(); if (matchMedia('(max-width:800px)').matches) $('wish').scrollIntoView(); } };
    return b;
  }));
  if (!S.people.length) {
    const b = el('button', 'Add employees', 'main'), p = el('p', 'Your employee list is still empty. Once it is filled, birthdays and work anniversaries show up here and go out by themselves.');
    b.type = 'button'; b.onclick = () => run(null, () => show('staff')); p.append(el('br'), el('br'), b); $('day-list').append(p);
  } else if (!W.rows.length) $('day-list').append(el('p', $('day').value > $('day').max || $('day').value < $('day').min ? 'The website only knows the next 90 days.' : $('day').value === localDate() ? 'No wishes today.' : 'No wishes on this day.', 'soft'));
  $('wish').hidden = !w;
  if (!w) return;
  const open = canSend(w), scheduled = w.status === 'scheduled', change = open || scheduled;
  $('w-title').textContent = `${label(w.occasion.replace('festival: ', ''))}: ${w.name}`;
  $('w-status').className = 'status ' + w.status;
  $('w-status').textContent = [wishStatus(w), !change && w.cc.length && 'CC: ' + ccText(w.cc, S.people), w.note, w.changed_by && 'Last changed on the website by ' + w.changed_by].filter(Boolean).join('. ');
  $('w-subject').readOnly = $('w-message').readOnly = !change;
  $('w-marks').textContent = (w.subject + w.message).includes('[years]') ? '[years] is filled in for you.' : (w.subject + w.message).includes('[name]') ? '[name] is filled in for each person.' : '';
  $('w-cc').hidden = !change || w.key.endsWith('|*');  // a festival mail goes to everyone already
  $('w-send').hidden = $('w-clear').hidden = !change; $('w-save').hidden = $('w-at-box').hidden = !change;
  $('w-save').textContent = scheduled ? 'Save changes' : 'Schedule';
  $('w-send').className = later || scheduled ? '' : 'main'; $('w-save').className = later || scheduled ? 'main' : '';
  $('w-skip').hidden = w.status === 'sent' || w.status === 'cancelled';
  $('w-skip').textContent = { skipped: 'Undo skip', scheduled: 'Cancel schedule' }[w.status] || 'Skip';
  noteDay();
}
function noteDay() {
  const day = $('w-at').value.slice(0, 10), own = W.current.day;
  $('w-at-note').textContent = !day || day === own ? '' : `The day itself is ${dayName(own, { day: 'numeric', month: 'long' })}.` + (day > own ? ' This is later, so "Belated" is added to the subject.' : '');
}

$('w-clear').onclick = () => {
  if (W.typed && !confirm('Delete the text you have changed?')) return;
  $('w-subject').value = $('w-message').value = ''; W.typed = true; $('w-subject').focus();
};

function wishTime() {
  const at = new Date($('w-at').value), last = new Date(W.current.day + 'T24:00');
  last.setDate(last.getDate() + MOVE);
  if (isNaN(at)) throw new Error('Choose a day and time.');
  if (isPast(at)) throw new Error('Choose a time that is still to come.');
  if (at >= last) throw new Error(`Choose a day that is at most ${MOVE} days after the day itself.`);
  return at.toISOString();
}
async function askFor(wishes, action, at, done) {
  if (['schedule', 'send'].includes(action)) myMailbox();
  try {
    for (const w of wishes) {
      const [subject, message, cc] = w.key === W.current.key ? [$('w-subject').value.trim(), $('w-message').value.trim(), wishCC.get()] : [w.subject, w.message, w.cc];
      if (['schedule', 'send'].includes(action) && !(subject && message)) throw new Error('Please fill in both the subject and the message.');
      await data('rpc/request_wish', 'POST', { wish_key: w.key, last_request: w.request_id, action, new_subject: subject, new_message: message, new_send_at: at || null, new_cc: cc });
    }
    W.typed = false;
    wake().then(() => S.page === 'today' && S.login && loadDay()).catch(() => {});
    toast(action === 'send' && !S.on ? 'Saved. It goes out as soon as sending works.' : done);
  } finally { await loadDay().catch(() => {}); }  // what was typed stays in the form if it did not work
}
$('w-save').onclick = e => run(e.target, async () => {
  const w = W.current, at = wishTime(); wishCC.check([w.key]);
  await askFor([w], 'schedule', at, (w.status === 'scheduled' ? 'Saved. Scheduled for ' : 'Scheduled for ') + when(at));
});
$('w-send').onclick = e => run(e.target, async () => {
  const w = W.current; wishCC.check([w.key]);
  const who = w.name + ccQuestion(wishCC.get(), S.people, [w.key.split('|').pop()]);
  if (!confirm(w.day > localDate() ? `This wish is for ${dayName(w.day, { day: 'numeric', month: 'long' })}. Send it today anyway? ${who}, from ${myMailbox()}` : `Send this wish now? ${who}, from ${myMailbox()}`)) return;
  await askFor([w], 'send', null, 'On its way');
});
$('w-skip').onclick = e => run(e.target, async () => {
  const w = W.current, action = { skipped: 'unskip', scheduled: 'cancel' }[w.status] || 'skip';
  if (!mayLeave()) return;
  await askFor([w], action, null, { skip: 'Skipped', unskip: 'No longer skipped', cancel: 'Cancelled. It will not go out.' }[action]);
});
$('send-all').onclick = e => run(e.target, async () => {
  const ready = W.rows.filter(w => w.status === 'ready'), later = $('day').value > localDate();
  const at = !later ? null : W.current.status === 'ready' ? wishTime() : new Date(`${W.day}T${S.auto || '09:00'}`);  // not the day another wish was moved to
  if (W.current.status === 'ready') wishCC.check([W.current.key]);
  if (!confirm(later ? `Schedule ${ready.length} wishes for ${when(at)}, from ${myMailbox()}?` : `Send ${ready.length} wishes now, from ${myMailbox()}?`)) return;
  await askFor(ready, later ? 'schedule' : 'send', at, later ? 'Scheduled for ' + when(at) : 'On their way');
});

async function loadUpcoming() {
  const rows = [];
  for (let page; !page || page.length;) {
    page = await data(`wishes?select=key,day,occasion,name,department,status,send_at,note,request&or=(day.gte.${localDate()},status.eq.scheduled)&order=day,occasion,name,key&limit=1000&offset=${rows.length}`);
    rows.push(...page);
  }
  $('upcoming-rows').replaceChildren(...rows.map(expected).map(w => {
    const tr = el('tr'), last = el('td'), open = el('button', 'Open'); open.type = 'button'; last.append(open);
    open.setAttribute('aria-label', `Open ${label(w.occasion)}, ${w.name}`);
    open.onclick = () => goTo(w);
    tr.append(el('td', dayName(w.day, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })), el('td', label(w.occasion)), el('td', w.name), el('td', w.department || (w.key.endsWith('|*') ? 'All' : '')), statusCell('td', w), last);
    return tr;
  }));
  if (!rows.length) { const tr = el('tr'), td = el('td', 'Nothing coming up.', 'soft'); td.colSpan = 6; tr.append(td); $('upcoming-rows').append(tr); }
}
window.onbeforeunload = e => { if (S.typed || W.typed || T.typed || E.typed) e.preventDefault(); };
setInterval(() => { if (!$('app').hidden && !document.hidden) refresh(true).catch(() => {}); }, 15000);

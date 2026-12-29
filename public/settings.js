'use strict';
/* The Settings page, only for people who may open it: the mailbox, who gets the mails, automatic wishes and festivals. */
$('settings').innerHTML = `
  <div class="bar title"><h2>Settings</h2></div>
  <div class="cols">
    <form class="panel" id="e-form">
      <h3 class="top">Mailbox</h3>
      <p id="e-mailbox" role="status"></p>
      <div class="field"><label for="e-sender">Send mails from this mailbox</label><input type="email" id="e-sender" required></div>
      <div class="field"><label for="e-name">Name under each mail</label><input type="text" id="e-name" maxlength="100" placeholder="HR Team" required></div>
      <div class="field" id="e-test-box" hidden><label for="e-test">Test address</label><input type="email" id="e-test" required>
        <small>In test mode every mail goes here, not to the employees.</small></div>
      <div class="field"><label for="e-expires">Last day of the app's key for Microsoft</label><input type="date" id="e-expires">
        <small>IT chooses this day when they make the key. You get a warning 30 days before it.</small></div>
      <div class="bar"><button class="main" id="e-save">Save</button><button type="button" id="e-connect"></button></div>
    </form>
    <div>
      <div class="panel gap" id="v-box" hidden>
        <h3 class="top">Who gets the mails</h3>
        <p id="v-now"></p>
        <button type="button" id="v-open"></button>
        <div id="v-panel" hidden>
          <p id="v-what"></p>
          <ul id="v-facts"></ul>
          <div id="v-list-box"><strong>Already scheduled. These will go to the employees too:</strong>
            <ul id="v-list"></ul><p class="soft">Was one of these only a test? Cancel it first, on Today, Upcoming or New mail.</p></div>
          <div class="problems" id="v-stop" hidden></div>
          <div class="bar"><button type="button" class="main" id="v-on">Send to the employees from now on</button><button type="button" id="v-close">Cancel</button></div>
        </div>
      </div>
      <form class="panel" id="a-form">
        <h3 class="top">Automatic wishes</h3>
        <label class="check"><input type="checkbox" id="a-on"> Send each day's wishes by themselves</label>
        <div class="field"><label for="a-time">At this time (India)</label><input type="time" id="a-time" required></div>
        <button class="main" id="a-save">Save</button>
      </form>
    </div>
  </div>
  <form class="panel festivals" id="f-form">
    <h3 class="top">Festivals</h3>
    <p class="soft">On each of these days everyone gets a mail. [name] becomes the person's name.</p>
    <div id="f-rows"></div>
    <div class="bar"><button class="main" id="f-save">Save festivals</button><button type="button" id="f-add">Add a festival</button></div>
  </form>`;

const E = { found: null, live: null, typed: false };  // typed: something on this page that is not saved yet
const SETTING_FIELDS = { sender_email: 'e-sender', receiver_email: 'e-test', sender_name: 'e-name', key_expires: 'e-expires' };
async function loadSettings() {
  if (E.typed) return;
  const found = E.found = await api('/api/settings');
  for (const k in SETTING_FIELDS) $(SETTING_FIELDS[k]).value = found[k];
  $('e-mailbox').className = 'status ' + (found.mailbox.connected && !found.mailbox.problem ? 'sent' : 'failed');
  $('e-mailbox').textContent = !found.mailbox.at ? 'Not connected yet. Press Connect mailbox below.' : found.mailbox.problem || `Connected on ${when(found.mailbox.at)}.`;
  $('e-connect').textContent = found.mailbox.connected ? 'Connect again' : 'Connect mailbox';
  $('a-on').checked = found.auto.on; $('a-time').value = found.auto.time;
  $('v-now').textContent = found.live ? `Live: every mail goes to the employee's own address.` : `Test mode: every mail goes to ${found.receiver_email || 'the test address'}, not to the employees.`;
  $('v-open').textContent = found.live ? 'Back to test mode' : 'Send to the employees…'; $('v-panel').hidden = true; $('v-open').hidden = false;
  $('e-test-box').hidden = $('v-box').hidden = found.live;  // nothing about testing once mails go to the employees
  $('f-rows').replaceChildren(); found.festivals.forEach(addFestival);
}
const mayLeaveSettings = () => !E.typed || confirm('Leave Settings without saving your changes?');
async function saved(text) { E.typed = false; await loadSettings(); toast(text); }

for (const id of ['e-form', 'a-form', 'f-form']) $(id).oninput = () => E.typed = true;
const mailboxFields = () => Object.fromEntries(Object.entries(SETTING_FIELDS).map(([k, id]) => [k, $(id).value.trim()]));
$('e-form').onsubmit = e => { e.preventDefault(); run($('e-save'), async () => { await api('/api/settings/save', mailboxFields()); await saved('Saved'); }); };

// Microsoft's own page opens, and it sends the person back to here
$('e-connect').onclick = () => run($('e-connect'), async () => {
  if (!$('e-form').reportValidity()) return;
  await api('/api/settings/save', mailboxFields());
  const reply = await fetch('/api/connect', { method: 'POST', headers: { Authorization: 'Bearer ' + await token() } });
  const found = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Error(found.error || 'This did not work. Try again in a minute.');
  E.typed = false; location.assign(found.address);
});
const CONNECTED = {
  connected: ['The mailbox is connected.'], other: ['You signed in with another account than the mailbox on Settings, so it was not connected. Try again with the right one.', true],
  stopped: ['The mailbox was not connected, because the sign-in was cancelled.', true], again: ['That took too long or was opened twice. Press Connect mailbox again.', true],
  approval: ['Microsoft wants your IT to approve the app first. Ask them to click "Grant admin consent" for it.', true],
  key: ['Microsoft does not accept the app\'s key. Ask IT to check it.', true], failed: ['Microsoft did not connect the mailbox. Try again in a few minutes.', true],
};
async function backFromMicrosoft() {
  const word = new URLSearchParams(location.search).get('mailbox');
  if (!word) return;
  history.replaceState(null, '', location.pathname);
  if (S.owner && S.login) await show('settings');
  if (CONNECTED[word]) toast(...CONNECTED[word]);
}

$('a-form').onsubmit = e => { e.preventDefault(); run($('a-save'), async () => {
  await api('/api/settings/auto', { on: $('a-on').checked, time: $('a-time').value });
  await saved($('a-on').checked ? `Each day's wishes now go out by themselves at ${clock($('a-time').value)}.` : 'Automatic wishes are off.');
}); };

/* ---------- test mode or the employees ---------- */
$('v-open').onclick = () => run($('v-open'), async () => {
  if (!mayLeaveSettings()) return;
  if (E.found.live) {
    if (!confirm('Go back to test mode? Every mail then goes to the test address.')) return;
    await api('/api/settings/live/set', { on: false }); return saved('Test mode is on.');
  }
  const live = E.live = await api('/api/settings/live'), count = live.domains.reduce((n, d) => n + d[1], 0), facts = [];
  $('v-what').textContent = 'After this, each mail goes to the employee\'s own address.';
  if (count) facts.push(`${people(count)} can get mail: ` + live.domains.map(d => `${d[1]} at ${d[0]}`).join(', ') + '.');
  if (live.made_up) facts.push(`${people(live.made_up)} with a made-up address, such as example.com, will not get anything.`);
  facts.push(`The mails come from ${live.sender_email}. Employees see the name of that mailbox and can reply to it.`);
  facts.push(live.auto ? `The first automatic wishes go out ${live.auto.first > localDate() ? 'tomorrow' : 'today'} at ${clock(live.auto.time)}. Nothing goes out right away.` : 'Automatic wishes are off, so someone has to click Send now or Schedule.');
  $('v-facts').replaceChildren(...facts.map(f => el('li', f)));
  $('v-list-box').hidden = !live.scheduled.length;
  $('v-list').replaceChildren(...live.scheduled.map(s => el('li', `${when(s.send_at)}: ${s.what}`)));
  $('v-stop').hidden = !live.blocked; $('v-stop').textContent = live.blocked; $('v-on').hidden = !!live.blocked;
  $('v-panel').hidden = false; $('v-open').hidden = true;
});
$('v-close').onclick = () => { $('v-panel').hidden = true; $('v-open').hidden = false; };
$('v-on').onclick = () => run($('v-on'), async () => {
  if (!confirm('From now on mails go to the employees themselves. Continue?')) return;
  await api('/api/settings/live/set', { on: true, scheduled: E.live.scheduled }); await saved('Mails now go to the employees.');
});

/* ---------- festivals ---------- */
const FESTIVAL_FIELDS = [['date', 'Date', 'date'], ['name', 'Name', 'text', 60], ['greeting', 'Greeting, for the subject', 'text', 150], ['message', 'Message', 'area', 10000]];
function addFestival(row) {
  const box = el('fieldset', '', 'text'), remove = el('button', 'Remove', 'small');
  for (const [key, name, type, most] of FESTIVAL_FIELDS) {
    const l = el('label', name, 'field f-' + key), i = el(type === 'area' ? 'textarea' : 'input');
    if (type !== 'area') i.type = type;
    if (most) i.maxLength = most;
    i.required = true; i.value = row[key]; i.name = key; l.append(i); box.append(l);
  }
  remove.type = 'button'; remove.onclick = () => { box.remove(); E.typed = true; };
  box.append(remove); $('f-rows').append(box);
}
$('f-add').onclick = () => { addFestival({ date: '', name: '', greeting: '', message: '' }); E.typed = true; $('f-rows').lastChild.querySelector('input').focus(); };
$('f-form').onsubmit = e => { e.preventDefault(); run($('f-save'), async () => {
  const festivals = [...$('f-rows').children].map(b => Object.fromEntries(FESTIVAL_FIELDS.map(([k]) => [k, b.querySelector(`[name=${k}]`).value])));
  await api('/api/settings/festivals', { before: E.found.festivals, festivals }); await saved('Festivals saved');
}); };

function clearSettings() {
  E.found = E.live = null; E.typed = false;
  for (const id of ['e-form', 'a-form', 'f-form']) $(id).reset();
  for (const id of ['f-rows', 'v-list', 'v-facts', 'v-now', 'e-mailbox']) $(id).replaceChildren();
}

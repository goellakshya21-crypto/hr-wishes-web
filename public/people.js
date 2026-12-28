'use strict';
/* The People page. The website and the laptop's own page both use this file, and both have $, el, run, toast and api. */
$('staff').innerHTML = `
  <div class="bar title"><h2 id="s-title">People</h2>
    <button type="button" class="main push" id="s-add">Add employee</button><button type="button" id="s-import">Import from Excel</button>
    <button type="button" id="s-dummy" hidden>Load dummy data</button><button type="button" id="s-undo" disabled>Undo last change</button></div>
  <div class="problems" id="s-problems" hidden></div>

  <form class="panel pad gap" id="s-form" hidden>
    <h3 class="top" id="s-form-title"></h3>
    <div class="grid">
      <div class="field"><label for="p-name">Name</label><input type="text" id="p-name" required></div>
      <div class="field"><label for="p-email">Work email</label><input type="text" id="p-email" required></div>
      <div class="field"><label for="p-dept">Department (optional)</label><input type="text" id="p-dept"></div>
      <div class="field"><label for="p-dob">Birthday</label><input type="date" id="p-dob"></div>
      <div class="field"><label for="p-join">Joining date, for the work anniversary</label><input type="date" id="p-join"></div>
      <div class="field"><label for="p-wed">Wedding date, for the wedding anniversary</label><input type="date" id="p-wed"></div>
      <div class="field"><label for="p-id">Employee ID (optional)</label><input type="text" id="p-id"></div>
      <label class="check"><input type="checkbox" id="p-active"> Currently working here</label>
    </div>
    <p class="soft">Leave a date empty and that mail is not sent.</p>
    <button class="main" id="s-save">Save</button> <button type="button" id="s-cancel">Cancel</button>
  </form>

  <div class="panel pad gap" id="i-panel" hidden>
    <h3 class="top">Import from Excel</h3>
    <p>Choose your file. It gets cleaned and checked first, and nothing is saved until you say so.</p>
    <ul class="soft">
      <li>One row per person, with at least a <strong>Name</strong> and an <strong>Email</strong> column.</li>
      <li><strong>Date of birth</strong> gives a birthday mail, <strong>Joining date</strong> a work anniversary mail and <strong>Wedding date</strong> a wedding anniversary mail.</li>
      <li>If a date is empty, that mail is not sent. The columns can be in any order, and extra columns are ignored.</li></ul>
    <div class="grid">
      <div class="field"><label for="i-file">Excel or CSV file</label><input type="file" id="i-file" accept=".xlsx,.xlsm,.csv,.txt"></div>
      <div class="field"><label for="i-mode">What to do</label>
        <select id="i-mode"><option value="add">Add to the current list</option><option value="replace">Replace the whole list</option></select></div>
    </div>
    <details class="field"><summary>Or paste rows copied from Excel</summary><textarea id="i-text" aria-label="Pasted rows"></textarea></details>
    <button type="button" class="main" id="i-check">Clean and check</button> <button type="button" id="i-cancel">Cancel</button>
    <div id="i-result" hidden>
      <h3 id="i-summary"></h3>
      <div class="problems" id="i-problems" hidden></div>
      <ul class="soft" id="i-notes"></ul>
      <div class="field" id="i-order-box"><label for="i-order">Dates like 05/06/1994 mean</label>
        <select id="i-order"><option value="auto">Work it out from the file</option><option value="day">5 June (day first)</option><option value="month">May 6 (month first)</option></select></div>
      <details class="field" id="i-columns-box"><summary>Which column is which</summary>
        <div class="scroll"><table><thead><tr><th>In your file</th><th>Example</th><th>Used as</th></tr></thead><tbody id="i-columns"></tbody></table></div></details>
      <div id="i-flagged-box"><h3>Please look at these</h3>
        <p class="soft">Correct anything that is wrong, then tick the row to include it. Rows without a tick are left out.</p>
        <div id="i-flagged"></div></div>
      <div id="i-ready-box"><h3 id="i-ready-title"></h3>
        <div class="scroll"><table><thead><tr><th></th><th>Name</th><th>Email</th><th>Department</th><th>Birthday</th><th>Joined</th><th>Wedding</th><th>What was cleaned</th></tr></thead><tbody id="i-rows"></tbody></table></div></div>
      <p><button type="button" class="main" id="i-save"></button></p>
    </div>
  </div>

  <div class="panel list scroll"><table><thead><tr><th>ID</th><th>Name and email</th><th>Department</th><th>Birthday</th><th>Joined</th><th>Wedding</th><th></th></tr></thead><tbody id="s-rows"></tbody></table></div>`;

const longDate = s => s ? new Date(s + 'T00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '';
const isoOr = s => /^\d{4}-\d\d-\d\d$/.test(s) ? longDate(s) : s;
const readFile = f => new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok({ name: f.name, data: r.result.split(',')[1] || '' }); r.onerror = () => bad(new Error('Could not read ' + f.name)); r.readAsDataURL(f); });

/* ---------- the list ---------- */
const FIELD_INPUTS = { name: 'p-name', email: 'p-email', department: 'p-dept', date_of_birth: 'p-dob', joining_date: 'p-join', wedding_date: 'p-wed', employee_id: 'p-id' };
const DATE_FIELDS = ['date_of_birth', 'joining_date', 'wedding_date'];
let editing = null;  // the row being changed, as it was when the form opened
const rowOf = r => ({ row: r.row, employee_id: r.employee_id, name: r.name, email: r.email });
async function loadStaff() {
  const found = await api('/api/staff');
  $('s-title').textContent = 'People (' + found.rows.length + ')';
  $('s-undo').disabled = !found.can_undo; $('s-dummy').hidden = !(found.can_load_dummy && window.CAN_LOAD_DUMMY);
  $('s-problems').hidden = !found.problems.length;
  $('s-problems').replaceChildren(el('strong', 'Needs fixing'), ...found.problems.map(p => el('div', p)));
  $('s-rows').replaceChildren(...found.rows.map(r => {
    const tr = el('tr'), name = el('td', r.name), last = el('td', '', 'buttons'), change = el('button', 'Edit'), remove = el('button', 'Remove');
    change.type = remove.type = 'button';
    if (r.active.toLowerCase() !== 'yes') name.append(el('small', ' (not working here)'));
    name.append(el('div', r.email, 'soft'));
    change.onclick = () => openForm(r);
    remove.onclick = () => run(remove, async () => {
      if (!confirm('Remove ' + r.name + ' from the list?')) return;
      await api('/api/staff/remove', rowOf(r)); closePanels(); await loadStaff(); toast('Removed ' + r.name);
    });
    last.append(change, ' ', remove);
    tr.append(el('td', r.employee_id), name, el('td', r.department), ...DATE_FIELDS.map(f => el('td', isoOr(r[f]), 'date')), last);
    return tr;
  }));
  if (!found.rows.length) { const tr = el('tr'), td = el('td', 'Nobody yet. Add an employee or import from Excel.', 'soft'); td.colSpan = 7; tr.append(td); $('s-rows').append(tr); }
}
function closePanels() { $('s-form').hidden = $('i-panel').hidden = true; }
function openForm(r) {
  closePanels(); editing = r ? rowOf(r) : null;
  $('s-form-title').textContent = r ? 'Edit ' + r.name : 'Add employee';
  for (const k in FIELD_INPUTS) $(FIELD_INPUTS[k]).value = r ? r[k] : '';
  $('p-active').checked = !r || r.active.toLowerCase() === 'yes';
  $('s-form').hidden = false; $('s-form').scrollIntoView({ block: 'nearest' }); $('p-name').focus();
}
$('s-add').onclick = () => openForm();
$('s-cancel').onclick = closePanels;
$('s-form').onsubmit = e => { e.preventDefault(); run($('s-save'), async () => {
  const person = { active: $('p-active').checked ? 'yes' : 'no' };
  for (const k in FIELD_INPUTS) person[k] = $(FIELD_INPUTS[k]).value;
  await api('/api/staff/save', { person, original: editing }); closePanels(); await loadStaff(); toast('Saved ' + person.name);
}); };
$('s-dummy').onclick = e => run(e.target, async () => {
  if (!confirm('Replace the current list with made-up employees? You can undo this.')) return;
  await api('/api/staff/dummy', {}); closePanels(); await loadStaff(); toast('Dummy data loaded');
});
$('s-undo').onclick = async e => {
  if (!confirm('Put back the list as it was before the last change?')) return;
  await run(e.target, async () => { await api('/api/staff/undo', {}); closePanels(); toast('Last change undone'); }); run(null, loadStaff);
};

/* ---------- import from Excel ---------- */
let review = null, columnChoice = null;
const FIELD_LABELS = { '': 'Not used', name: 'Name', first_name: 'First name', last_name: 'Last name', email: 'Email', date_of_birth: 'Date of birth', joining_date: 'Joining date', wedding_date: 'Wedding date', leaving_date: 'Leaving date', department: 'Department', employee_id: 'Employee ID', active: 'Status' };
const newSource = () => { $('i-result').hidden = true; columnChoice = null; $('i-order').value = 'auto'; };
$('s-import').onclick = () => { closePanels(); $('i-panel').hidden = false; newSource(); $('i-file').focus(); };
$('i-cancel').onclick = closePanels;
$('i-text').oninput = () => { $('i-file').value = ''; newSource(); };
$('i-file').onchange = () => { $('i-text').value = ''; newSource(); };
async function cleanFile() {
  const file = $('i-file').files[0], most = window.MAX_FILE_MB || 10;
  if (!file && !$('i-text').value.trim()) throw new Error('Choose a file first.');
  if (file && file.size > most * 1024 * 1024) throw new Error(`This file is over ${most} MB.`);
  review = await api('/api/staff/clean', { file: file ? await readFile(file) : null, text: $('i-text').value,
    order: $('i-order').value, replace: $('i-mode').value === 'replace', columns: columnChoice });
  showReview();
}
$('i-check').onclick = e => run(e.target, cleanFile);
$('i-order').onchange = $('i-mode').onchange = () => { if (!$('i-result').hidden) run($('i-save'), cleanFile); };
function showReview() {
  const of = s => review.rows.filter(r => r.status === s), ready = of('ready'), flagged = [...of('problem'), ...of('check')], twins = of('duplicate');
  $('i-summary').textContent = review.missing.length ? 'Please choose which column is: ' + review.missing.join(', ')
    : [ready.length + ' ready', of('check').length + ' to check', of('problem').length + ' to fix', twins.length + (twins.length === 1 ? ' duplicate' : ' duplicates') + ' left out'].join(', ');
  $('i-problems').hidden = true;
  $('i-notes').replaceChildren(...[...review.notes, ...twins.map(r => `Row ${r.row} (${r.person.name}): ${r.issues[0]}`)].map(n => el('li', n)));
  $('i-order-box').hidden = !review.ask_order && $('i-order').value === 'auto';
  $('i-columns').replaceChildren(...review.columns.map(c => {
    const tr = el('tr'), td = el('td'), pick = el('select');
    for (const f in FIELD_LABELS) { const o = el('option', FIELD_LABELS[f]); o.value = f; pick.append(o); }
    pick.value = c.field; pick.setAttribute('aria-label', 'Use ' + c.title + ' as');
    pick.onchange = () => {
      columnChoice = {};
      review.columns.forEach(x => { if (x.field && x !== c && x.field !== pick.value) columnChoice[x.field] = x.index; });
      if (pick.value) columnChoice[pick.value] = c.index;
      run($('i-save'), cleanFile);
    };
    td.append(pick); if (c.guessed) td.append(el('small', ' Guessed, please check'));
    tr.append(el('td', c.title), el('td', c.sample), td); return tr;
  }));
  $('i-columns-box').open = review.missing.length > 0 || review.columns.some(c => c.guessed) || !!columnChoice;

  $('i-flagged-box').hidden = !flagged.length;
  $('i-flagged').replaceChildren(...flagged.map(r => {
    const box = el('div', '', r.status === 'problem' ? 'flag problem' : 'flag'), head = el('label', '', 'check'), tick = el('input'), grid = el('div', '', 'grid');
    tick.type = 'checkbox'; tick.onchange = countImport;
    head.append(tick, el('strong', `Row ${r.row}: ${r.person.name || 'no name'}`), el('span', r.status === 'problem' ? 'Needs fixing' : r.action === 'Update' ? 'Check (updates someone in the list)' : 'Check', 'status ' + (r.status === 'problem' ? 'failed' : '')));
    const list = el('ul'); list.append(...r.issues.map(i => el('li', i)));
    r.inputs = {};
    for (const f of ['name', 'email', 'department', ...DATE_FIELDS, 'employee_id']) {
      const l = el('label', FIELD_LABELS[f]), i = el('input'); i.type = DATE_FIELDS.includes(f) ? 'date' : 'text'; i.value = r.person[f];
      i.oninput = () => { tick.checked = true; countImport(); }; l.append(i); grid.append(l); r.inputs[f] = i;
    }
    const l = el('label', 'Still working here'), s = el('select');
    for (const [v, n] of [['', 'Not given'], ['yes', 'Yes'], ['no', 'No']]) { const o = el('option', n); o.value = v; s.append(o); }
    s.value = r.person.active; s.onchange = () => { tick.checked = true; countImport(); }; l.append(s); grid.append(l); r.inputs.active = s;
    r.tick = tick; box.append(head, list, grid); return box;
  }));
  $('i-ready-box').hidden = !ready.length; $('i-ready-title').textContent = 'Ready (' + ready.length + ')';
  $('i-rows').replaceChildren(...ready.map(r => { const p = r.person, tr = el('tr');
    tr.append(...[r.action, p.name + (p.active === 'no' ? ' (not working here)' : ''), p.email, p.department, ...DATE_FIELDS.map(f => longDate(p[f])), r.fixed.join('; ')].map(c => el('td', c))); return tr; }));
  $('i-result').hidden = false; countImport();
}
const importRows = () => review.rows.filter(r => r.status === 'ready' || (r.tick && r.tick.checked)).map(r => ({ row: r.row,
  person: r.inputs ? Object.fromEntries(Object.entries(r.inputs).map(([f, i]) => [f, i.value])) : r.person }));
function countImport() {
  const n = importRows().length;
  $('i-save').hidden = !n; $('i-save').textContent = ($('i-mode').value === 'replace' ? 'Replace list with ' : 'Import ') + n + (n === 1 ? ' person' : ' people');
}
$('i-save').onclick = e => run(e.target, async () => {
  const rows = importRows(), left = review.rows.filter(r => r.tick && !r.tick.checked).length;
  if (left && !confirm(left + ' flagged ' + (left === 1 ? 'row is' : 'rows are') + ' not ticked and will be left out. Continue?')) return;
  const { problems, saved } = await api('/api/staff/import', { rows, replace: $('i-mode').value === 'replace' });
  $('i-problems').hidden = !problems.length;
  if (problems.length) {
    $('i-problems').replaceChildren(el('strong', 'Nothing was saved yet. Please fix these first:'), ...problems.map(p => el('div', p)));
    $('i-summary').scrollIntoView(); return;
  }
  clearStaff(); await loadStaff(); toast('Imported ' + saved + (saved === 1 ? ' person' : ' people'));
});

// Leaves nobody's details behind on the page
function clearStaff() {
  review = columnChoice = editing = null; $('s-form').reset(); $('i-text').value = $('i-file').value = ''; $('i-result').hidden = true; closePanels();
  for (const id of ['s-rows', 'i-rows', 'i-flagged', 'i-columns', 'i-notes', 'i-problems', 's-problems']) $(id).replaceChildren();
}

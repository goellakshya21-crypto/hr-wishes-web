'use strict';
/* Who gets a copy (CC). The website and the program behind it use the same list.
   A choice is a list of "all", "dept:Sales" and "id:E001". Who that is gets looked up when the mail goes out. */
const CC_MOST_TO = 10;  // people in Send to, because everyone in CC gets a copy of each person's mail

const ccPeople = (cc, people, but = []) => people.filter(p => !but.includes(p.employee_id)
  && ['all', 'dept:' + p.department, 'id:' + p.employee_id].some(c => cc.includes(c)));
const ccSame = (a, b) => JSON.stringify([...a].sort()) === JSON.stringify([...b].sort());
function ccText(cc, people) {
  if (cc.includes('all')) return 'Everyone';
  const names = cc.map(c => c.startsWith('dept:') ? c.slice(5) + ' department' : (people.find(p => p.employee_id === c.slice(3)) || { name: c.slice(3) }).name);
  return names.slice(0, 3).join(', ') + (names.length > 3 ? ` and ${names.length - 3} more` : '');
}
// For the question before sending. to: the IDs of those who get the mail itself
function ccQuestion(cc, people, to) {
  const n = ccPeople(cc, people, to.length === 1 ? to : []).length;
  return !n ? '' : `, with ${n} ${n === 1 ? 'person' : 'people'} in CC` + (to.length > 1 ? ` (they get ${to.length} mails, one for each person)` : '');
}

// Puts the choice in a .field. id: for its label. changed: called when someone chooses something else
function ccPicker(box, id, changed = () => {}) {
  const title = el('label', 'CC, who gets a copy'), select = el('select'), list = el('div', '', 'people'), help = el('small');
  title.htmlFor = select.id = id;
  list.setAttribute('role', 'group'); list.setAttribute('aria-label', 'In CC');
  box.replaceChildren(title, select, list, help);
  const boxes = () => [...list.querySelectorAll('input')];
  const get = () => select.value === 'pick' ? boxes().filter(c => c.checked).map(c => c.value) : select.value ? [select.value] : [];
  function draw() {
    list.hidden = select.value !== 'pick';
    help.textContent = select.value ? 'They get the same mail, and everyone can see who got it.' : '';
  }
  // same: it is still the same mail, so leave the list open while someone is choosing
  function set(cc, same) {
    if (same && ccSame(cc, get())) return;
    const one = cc.length === 1 && [...select.options].some(o => o.value === cc[0]);
    select.value = !cc.length ? '' : one ? cc[0] : 'pick';
    for (const c of boxes()) c.checked = !one && cc.includes(c.value);
    draw();
  }
  select.onchange = list.onchange = () => { draw(); changed(); };
  return {
    get, set,
    fill(people) {
      const before = get(), picking = select.value === 'pick', names = people.map(p => p.name);
      const departments = [...new Set(people.map(p => p.department))].filter(Boolean).sort();
      select.replaceChildren(new Option('Nobody', ''), new Option(`Everyone (${people.length})`, 'all'),
        ...departments.map(d => new Option(d + ' department', 'dept:' + d)), new Option('Choose departments or people…', 'pick'));
      const line = (value, text) => { const l = el('label', '', 'check'), c = el('input'); c.type = 'checkbox'; c.value = value; l.append(c, text); return l; };
      list.replaceChildren(...departments.map(d => line('dept:' + d, `Whole ${d} department`)), ...people.map(p => line('id:' + p.employee_id,
        p.name + (p.department ? ` (${p.department})` : '') + (names.filter(n => n === p.name).length > 1 ? `, ID ${p.employee_id}` : ''))));
      set(before);
      if (picking) { select.value = 'pick'; for (const c of boxes()) c.checked = before.includes(c.value); }
      draw();
    },
    // Before sending. to: the IDs of those who get the mail itself
    check(to) {
      if (select.value === 'pick' && !get().length) throw new Error('Tick who is in CC, or choose Nobody there.');
      if (get().length && to.length > CC_MOST_TO) throw new Error(`Everyone in CC gets a copy of each person's mail, so CC only works for up to ${CC_MOST_TO} people in Send to.`);
    },
  };
}

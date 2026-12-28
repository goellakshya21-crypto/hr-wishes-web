'use strict';
/* The Templates page: the texts of the mails that go out by themselves. Used by the website and by the laptop's own page. */
$('templates').innerHTML = `
  <div class="bar title"><h2>Automatic templates</h2></div>
  <p class="soft">These texts are used for the mails that go out by themselves. Wishes that are already scheduled keep the text they have.</p>
  <div class="problems" id="t-problems" hidden></div>
  <div class="cols">
    <div class="panel list" id="t-list"></div>
    <form class="panel pad" id="t-form" hidden>
      <h3 class="top" id="t-title"></h3>
      <p class="soft" id="t-note"></p>
      <div id="t-texts"></div>
      <div class="bar"><button class="main" id="t-save">Save</button><button type="button" id="t-add">Add another text</button>
        <button type="button" id="t-restore">Put the standard texts back</button></div>
    </form>
  </div>`;

const T = { occasions: [], current: null, typed: false };
async function loadTexts() {
  if (T.typed) return;  // someone is still writing
  const found = await api('/api/texts'), key = T.current && T.current.key;
  T.occasions = found.occasions;
  $('t-problems').hidden = !found.problems.length; $('t-problems').replaceChildren(...found.problems.map(p => el('div', p)));
  openTexts(T.occasions.find(o => o.key === key) || T.occasions[0]);
}
function openTexts(occasion) {
  T.current = occasion; T.typed = false;
  $('t-list').replaceChildren(...T.occasions.map(o => {
    const b = el('button', '', 'item'), n = o.texts.length; b.type = 'button'; b.setAttribute('aria-current', o === occasion);
    b.append(el('strong', o.title), el('span', n + (n === 1 ? ' text' : ' texts') + (o.changed ? ', changed' : ''), 'status'));
    b.onclick = () => { if (o !== T.current && (!T.typed || confirm('Leave this template without saving your changes?'))) { openTexts(o); if (matchMedia('(max-width:800px)').matches) $('t-form').scrollIntoView(); } };
    return b;
  }));
  $('t-form').hidden = !occasion;
  if (!occasion) return;
  $('t-title').textContent = occasion.title; $('t-restore').hidden = !occasion.changed;
  $('t-texts').replaceChildren(); occasion.texts.forEach(addText); noteTexts();
}
function addText(text) {
  const box = el('fieldset', '', 'text'), subject = el('input'), message = el('textarea'), remove = el('button', 'Remove this text', 'small');
  subject.type = 'text'; subject.maxLength = 200; message.maxLength = 10000; subject.required = message.required = true; remove.type = 'button';
  subject.value = text.subject; message.value = text.message;
  for (const [name, field] of [['Subject', subject], ['Message', message]]) { const l = el('label', name, 'field'); l.append(field); box.append(l); }
  remove.onclick = () => { box.remove(); T.typed = true; noteTexts(); };
  box.append(remove); $('t-texts').append(box);
}
function noteTexts() {
  const boxes = [...$('t-texts').children];
  for (const b of boxes) b.lastChild.hidden = boxes.length < 2;
  $('t-add').disabled = boxes.length >= 20;
  $('t-note').textContent = '[name] becomes the person\'s name' + (T.current.years ? ', and [years] becomes the number of years, such as "5 years"' : '') + '. "Dear …", the picture and the HR sign-off are added for you.'
    + (boxes.length > 1 ? ' Each person gets one of these texts, and another one next year.' : '');
}
$('t-form').oninput = () => T.typed = true;
$('t-add').onclick = () => { addText({ subject: T.current.texts[0].subject, message: '' }); T.typed = true; noteTexts(); $('t-texts').lastChild.querySelector('textarea').focus(); };
$('t-form').onsubmit = e => { e.preventDefault(); run($('t-save'), async () => {
  const texts = [...$('t-texts').children].map(b => ({ subject: b.querySelector('input').value, message: b.querySelector('textarea').value }));
  await api('/api/texts/save', { key: T.current.key, before: T.current.texts, texts });
  T.typed = false; await loadTexts(); toast('Saved. New mails use this from now on.');
}); };
$('t-restore').onclick = e => run(e.target, async () => {
  if (!confirm(`Delete your texts for ${T.current.title} and use the standard ones again?`)) return;
  await api('/api/texts/restore', { key: T.current.key });
  T.typed = false; await loadTexts(); toast('The standard texts are back');
});

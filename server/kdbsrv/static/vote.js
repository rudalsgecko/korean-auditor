// One problem at a time. Options arrive already shuffled; the server maps the position back
// to the option, so the page never learns which one is the original.
(() => {
  const data = JSON.parse(document.getElementById('data').textContent);
  const problems = data.problems;
  const $ = (id) => document.getElementById(id);
  const total = problems.length;
  let index = problems.findIndex(p => !p.done);
  let picked = null, editing = false, busy = false;
  const tags = new Set();

  function withMark(text, sentence) {
    const frag = document.createDocumentFragment();
    const at = sentence ? text.indexOf(sentence) : -1;
    if (at < 0) { frag.append(text); return frag; }
    const m = document.createElement('mark');
    m.textContent = sentence;
    frag.append(text.slice(0, at), m, text.slice(at + sentence.length));
    return frag;
  }

  function progress() {
    const done = problems.filter(p => p.done).length;
    $('progress').textContent = total ? `${done} / ${total}` : '';
    $('bar-fill').style.width = total ? `${100 * done / total}%` : '0';
  }

  function refresh() {
    document.querySelectorAll('#options li').forEach((li, i) => li.classList.toggle('picked', !editing && picked === i));
    $('edit-box').hidden = !editing;
    $('edit').firstChild.textContent = editing ? '보기에서 고르기 ' : '직접 고치기 ';
    $('next').disabled = busy || (editing ? !$('custom').value.trim() : picked === null);
  }

  function show() {
    progress();
    if (!total) { $('empty').hidden = false; return; }
    if (index < 0 || index >= total) { $('card').hidden = true; $('done').hidden = false; return; }
    const p = problems[index];
    picked = null; editing = false; tags.clear();
    $('card').hidden = false;
    $('doctype').textContent = p.doctype;
    $('heading').textContent = p.heading;
    $('prev').textContent = p.prev ? `앞 문장: ${p.prev}` : '';
    $('ask').textContent = p.kind === 'evidence'
      ? '이 문서에 쓸 글로 가장 나은 것을 고르세요. 노란 부분만 다릅니다.'
      : '이 문서에 쓸 글로 더 나은 것을 고르세요.';
    const ol = $('options');
    ol.replaceChildren();
    p.options.forEach((o, i) => {
      const li = document.createElement('li');
      const no = document.createElement('span'); no.className = 'no'; no.textContent = i + 1;
      const text = document.createElement('div'); text.className = 'text'; text.append(withMark(o.text, o.sentence));
      li.append(no, text);
      li.addEventListener('click', () => { editing = false; picked = i; refresh(); });
      ol.append(li);
    });
    const box = $('tags');
    box.replaceChildren();
    data.tags.forEach(t => {
      const b = document.createElement('button');
      b.type = 'button'; b.textContent = t; b.setAttribute('aria-pressed', 'false');
      b.addEventListener('click', () => { tags.has(t) ? tags.delete(t) : tags.add(t); b.setAttribute('aria-pressed', String(tags.has(t))); });
      box.append(b);
    });
    $('custom').value = '';
    $('error').hidden = true;
    refresh();
    window.scrollTo({top: 0});
  }

  async function send(pick) {
    if (busy) return;
    busy = true; refresh();
    const p = problems[index];
    try {
      const r = await fetch(data.vote_url, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({assignment_id: p.assignment_id, pick, custom_text: pick === 'custom' ? $('custom').value : '', tags: [...tags]})});
      if (!r.ok && r.status !== 409) throw new Error((await r.json()).detail || `오류 ${r.status}`);
      p.done = true;
      index = problems.findIndex(q => !q.done);
      busy = false;
      show();
    } catch (e) {
      busy = false;
      $('error').textContent = `보내지 못했습니다: ${e.message}. 다시 눌러 주세요.`;
      $('error').hidden = false;
      refresh();
    }
  }

  function toggleEdit() {
    editing = !editing;
    if (editing && !$('custom').value) $('custom').value = problems[index].options[picked ?? 0].text;
    refresh();
    if (editing) $('custom').focus();
  }

  $('next').addEventListener('click', () => send(editing ? 'custom' : picked));
  $('skip').addEventListener('click', () => send('skip'));
  $('edit').addEventListener('click', toggleEdit);
  $('custom').addEventListener('input', refresh);
  document.addEventListener('keydown', (e) => {
    if ($('card').hidden || e.metaKey || e.altKey || e.isComposing) return;
    if (document.activeElement === $('custom')) {  // typing: only Ctrl+Enter sends
      if (e.key === 'Enter' && e.ctrlKey && !$('next').disabled) send('custom');
      return;
    }
    if (e.ctrlKey) return;
    const n = parseInt(e.key, 10);
    if (n >= 1 && n <= problems[index].options.length) { editing = false; picked = n - 1; refresh(); }
    else if (e.key === 'Enter' && !$('next').disabled) { e.preventDefault(); send(editing ? 'custom' : picked); }
    else if (['s', 'S', 'ㄴ'].includes(e.key)) send('skip');
    else if (['e', 'E', 'ㄷ'].includes(e.key)) { e.preventDefault(); toggleEdit(); }
  });
  show();
})();

'use strict';

const $ = selector => document.querySelector(selector);
const presets = {
  neon: {name: 'Neon Grid', panel: '#0b131e', border: '#244b63', accent: '#38e7f7', detail: '#e944c8'},
  amber: {name: 'Amber Terminal', panel: '#1a140d', border: '#4c361a', accent: '#ffc45c', detail: '#d59346'},
  glacier: {name: 'Glacier', panel: '#0c1421', border: '#2d4368', accent: '#a7d0ff', detail: '#7884ff'}
};
const paletteLabels = {panel: 'Background', border: 'Border', accent: 'Accent', detail: 'Corner detail'};
let config, catalog, panels, selectedPage, selection;
let saved, saving = false, drag, draftTimer, liveTag, liveURL;
let selectedPanel = null, hardwarePage = null, pendingRemoval = null;

async function json(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || 'HTTP ' + response.status);
  }
  return response.json();
}

const draft = () => JSON.stringify(config);
const dirty = () => draft() !== saved;
const editable = () => selectedPanel === null;
const hiddenPanels = () => config.hidden_panels || [];
const page = () => config.pages[selectedPage];
function button(text, action, style = 'outline secondary') {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = style;
  node.textContent = text;
  node.onclick = action;
  return node;
}
function field(title, control) {
  const label = document.createElement('label');
  control.setAttribute("aria-label", title);
  label.append(title, control);
  return label;
}
function heading(section, text) {
  const title = document.createElement('h3');
  title.textContent = text;
  section.append(title);
}
function setStatus(message) {
  $('#status').textContent = message;
  $('#save').disabled = saving || !dirty();
}
function changed() {
  setStatus(dirty() ? 'Unsaved changes' : 'Layout saved');
  scheduleDraft();
}
function addOption(select, value, name) {
  select.add(new Option(name, value));
}
function selectField(entries, value, update) {
  const select = document.createElement('select');
  entries.forEach(([id, label]) => addOption(select, id, label));
  select.value = value;
  select.onchange = () => update(select.value);
  return select;
}
function inputField(type, value, update, options = {}) {
  const input = Object.assign(document.createElement('input'), {type, value}, options);
  input.oninput = () => update(input.value);
  return input;
}
function metricSelect(value, update) {
  const select = document.createElement('select');
  const groups = new Map();
  for (const metric of catalog.metrics) {
    if (!groups.has(metric.group)) {
      const group = document.createElement('optgroup');
      group.label = metric.group;
      groups.set(metric.group, group);
      select.append(group);
    }
    const name = metric.label + (metric.unit ? ' (' + metric.unit + ')' : '');
    groups.get(metric.group).append(new Option(name, metric.id));
  }
  if (value && !catalog.metrics.some(metric => metric.id === value)) addOption(select, value, value);
  select.value = value;
  select.onchange = () => update(select.value);
  return select;
}
function slotName(item) {
  return item.label || catalog.metrics.find(metric => metric.id === item.metric)?.label || item.metric;
}
function itemUpdate(item, name, value) {
  if (value === '') delete item[name];
  else item[name] = value;
  changed();
}

function wireDrag(node, kind, index, drop) {
  node.draggable = true;
  node.ondragstart = event => {
    drag = {kind, index};
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', String(index));
  };
  node.ondragover = event => {
    if (drag?.kind !== kind || drag.index === index) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    node.classList.add('drop-target');
  };
  node.ondragleave = () => node.classList.remove('drop-target');
  node.ondragend = () => {
    drag = null;
    node.classList.remove('drop-target');
  };
  node.ondrop = event => {
    node.classList.remove('drop-target');
    if (drag?.kind !== kind || drag.index === index) return;
    event.preventDefault();
    const from = drag.index;
    drag = null;
    drop(from, index);
  };
}
function movePage(from, to) {
  if (to < 0 || to >= config.pages.length) return;
  const active = page();
  const [moving] = config.pages.splice(from, 1);
  config.pages.splice(to, 0, moving);
  selectedPage = config.pages.indexOf(active);
  changed();
  renderEditor();
}
function selectPage(index) {
  selectedPage = index;
  selection = null;
  selectedPanel = null;
  renderEditor();
}
function pageButton(name, state, action, current) {
  const select = button('', action, 'page-select');
  const title = document.createElement('strong');
  title.textContent = name;
  select.append(title);
  if (state) {
    const label = document.createElement('small');
    label.textContent = state;
    select.append(label);
  }
  if (current) select.setAttribute('aria-current', 'page');
  return select;
}
function renderPages() {
  const list = $('#page-list');
  list.replaceChildren();
  config.pages.forEach((item, index) => {
    const row = document.createElement('li');
    const grip = document.createElement('span');
    grip.className = 'grip';
    grip.textContent = '⠿';
    grip.setAttribute('aria-hidden', 'true');
    const active = editable() && index === selectedPage;
    const onDeck = hardwarePage && !hardwarePage.panel_id && hardwarePage.page === item.name;
    const state = [active && 'Editing', onDeck && 'On deck'].filter(Boolean).join(' · ');
    row.append(grip, pageButton(item.name || 'Untitled page', state, () => selectPage(index), active));
    wireDrag(row, 'page', index, movePage);
    list.append(row);
  });
  $('#move-up').disabled = !editable() || selectedPage === 0;
  $('#move-down').disabled = !editable() || selectedPage === config.pages.length - 1;

  const monitorList = $('#monitor-list');
  monitorList.replaceChildren();
  panels.forEach(panel => {
    const row = document.createElement('li');
    const active = selectedPanel === panel.panel_id;
    const hidden = hiddenPanels().includes(panel.panel_id);
    const state = [
      hidden ? 'Removed' : 'Included',
      hardwarePage?.panel_id === panel.panel_id && 'On deck'
    ].filter(Boolean).join(' · ');
    row.append(pageButton(panel.name, state, () => {
      selectedPanel = panel.panel_id;
      selection = null;
      renderEditor();
    }, active));
    monitorList.append(row);
  });
  $('#monitor-count').textContent = (panels.length - hiddenPanels().length) + '/' + panels.length;
  $('#restore-panels').disabled = hiddenPanels().length === 0;
}
function confirmRemoval() {
  const dialog = $('#remove-dialog');
  const target = editable() ? page() : panels.find(item => item.panel_id === selectedPanel);
  $('#remove-title').textContent = 'Remove ' + (target.name || 'Untitled page') + '?';
  if (editable()) {
    if (config.pages.length <= 1) return;
    $('#remove-description').textContent = 'This editable page and its settings will be deleted when you save.';
    const index = selectedPage;
    pendingRemoval = () => {
      config.pages.splice(index, 1);
      changed();
      selectPage(Math.min(index, config.pages.length - 1));
    };
  } else {
    $('#remove-description').textContent = 'This panel will disappear from the left dial after saving. You can restore it any time.';
    pendingRemoval = () => {
      config.hidden_panels = [...hiddenPanels(), target.panel_id];
      changed();
      renderEditor();
    };
  }
  dialog.showModal();
}
function renderSelection() {
  const panel = panels.find(item => item.panel_id === selectedPanel);
  const removed = panel && hiddenPanels().includes(panel.panel_id);
  $('#selection-kind').textContent = editable() ? 'Editing page' : 'Monitoring panel';
  $('#selection-title').textContent = (panel || page()).name || 'Untitled page';
  $('#selection-help').textContent = editable() ? 'Select a tile to edit its settings. Page colors are in the theme editor.' :
    removed ? 'Removed from the deck. Restore this panel to bring it back.' :
      'This built-in layout updates automatically. You can remove it from the deck.';
  const remove = $('#remove-page');
  remove.textContent = removed ? 'Restore panel' : 'Remove page';
  remove.disabled = editable() && config.pages.length <= 1;
  remove.title = remove.disabled ? 'Keep at least one editable page' : '';
  remove.className = removed ? 'outline' : 'outline danger';
  remove.onclick = removed ? () => {
    config.hidden_panels = hiddenPanels().filter(id => id !== panel.panel_id);
    if (!config.hidden_panels.length) delete config.hidden_panels;
    changed();
    renderEditor();
  } : confirmRemoval;
}
function swapKeys(from, to) {
  const keys = page().keys;
  if (to < 0 || to >= keys.length) return;
  [keys[from], keys[to]] = [keys[to], keys[from]];
  selection = {kind: 'key', index: to};
  changed();
  renderEditor();
}
function slot(kind, item, index) {
  const target = button('', () => {
    selection = {kind, index};
    renderSlots();
    renderInspector();
    $('#'+kind+'s').children[index].focus();
  }, 'slot');
  target.setAttribute('aria-pressed', String(selection?.kind === kind && selection.index === index));
  const image = document.createElement('img');
  image.alt = '';
  image.draggable = false;
  const caption = document.createElement('small');
  caption.textContent = (index + 1) + ' · ' + slotName(item);
  target.append(image, caption);
  if (kind === 'key') wireDrag(target, kind, index, swapKeys);
  return target;
}
function renderSlots() {
  for (const [kind, items] of [['key', page().keys], ['dial', page().dials]]) {
    $('#'+kind+'s').replaceChildren(...items.map((item, index) => slot(kind, item, index)));
  }
  refreshDraft();
}
function section() {
  const element = document.createElement('section');
  $('#inspector').append(element);
  return element;
}
function renderTheme() {
  const target = section();
  heading(target, 'Page theme');
  const current = page();
  const preset = current.theme in presets ? current.theme : 'neon';
  target.append(field('Preset', selectField(
    Object.entries(presets).map(([id, values]) => [id, values.name]), preset, value => {
      current.theme = value;
      delete current.palette;
      changed();
      renderInspector();
    }
  )));
  const colors = document.createElement('div');
  colors.className = 'swatches';
  for (const [color, label] of Object.entries(paletteLabels)) {
    const value = current.palette?.[color] || presets[preset][color];
    colors.append(field(label, inputField('color', value, updated => {
      current.palette ??= {};
      current.palette[color] = updated;
      changed();
    })));
  }
  const actions = document.createElement('div');
  actions.className = 'actions';
  actions.append(button('Reset colors', () => {
    delete current.palette;
    changed();
    renderInspector();
  }));
  target.append(colors, actions);
}

function editStrip(target) {
  heading(target, 'Touch-strip metrics');
  const items = page().strip;
  items.forEach((metric, index) => {
    const row = document.createElement('div');
    row.className = 'pair';
    row.append(field('Metric ' + (index + 1), metricSelect(metric, v => {
      items[index] = v;
      changed();
    })));
    row.append(button('Remove', () => {
      items.splice(index, 1);
      changed();
      renderInspector();
    }));
    target.append(row);
  });
  const actions = document.createElement('div');
  actions.className = 'actions';
  const add = button('Add metric', () => {
    items.push('sys.cpu');
    changed();
    renderInspector();
  });
  add.disabled = items.length >= 8;
  actions.append(add);
  target.append(actions);
}
function editSlot(target, {kind, index}) {
  const items = page()[kind + 's'];
  const item = items[index];
  heading(target, (kind === 'key' ? 'Key ' : 'Dial ') + (index + 1));
  target.append(field('Metric', metricSelect(item.metric, v => {
    itemUpdate(item, 'metric', v);
    renderSlots();
  })));
  if (kind === 'key') {
    target.append(field('Style', selectField(
      catalog.key_styles.map(style => [style, style[0].toUpperCase() + style.slice(1)]),
      item.style || 'number', value => {
        itemUpdate(item, 'style', value);
        renderInspector();
      }
    )));
    target.append(field('Label', inputField('text', item.label || '', v => itemUpdate(item, 'label', v), {maxLength: 60})));
    target.append(field('Value override', inputField('text', item.text || '', v => itemUpdate(item, 'text', v), {maxLength: 120})));
    if (item.style === 'split') {
      target.append(field('Secondary metric', metricSelect(
        item.secondary || 'sys.gpupower', value => itemUpdate(item, 'secondary', value)
      )));
    }
    if (['bar', 'ring', 'heatmap'].includes(item.style)) {
      const range = document.createElement('div');
      range.className = 'pair';
      for (const [key, label] of [['lo', 'Minimum'], ['hi', 'Maximum']]) {
        range.append(field(label, inputField('number', item[key] ?? '', v => {
          itemUpdate(item, key, v === '' ? '' : Number(v));
        }, {step: 'any'})));
      }
      target.append(range);
    }
    target.append(field('Swap with key', selectField(
      [['', 'Choose a position'], ...items.flatMap((_, i) => i === index ? [] : [[String(i), 'Key ' + (i + 1)]])],
      '', to => { if (to !== '') swapKeys(index, Number(to)); }
    )));
  }
  const color = inputField('color', item.color || '#3898ec', value => itemUpdate(item, 'color', value));
  target.append(field('Metric color override', color));
  const actions = document.createElement('div');
  actions.className = 'actions';
  actions.append(button('Use automatic color', () => {
    itemUpdate(item, 'color', '');
    renderInspector();
  }));
  target.append(actions);
}
function renderInspector() {
  $('#inspector').replaceChildren();
  if (!editable()) {
    const target = section();
    heading(target, 'About this panel');
    const description = document.createElement('p');
    description.className = 'subtle';
    description.textContent = 'Use the leftmost dial to browse included panels on your Stream Deck.';
    target.append(description);
    return;
  }
  if (selection) {
    if (selection.kind === 'strip') editStrip(section());
    else editSlot(section(), selection);
  }
  renderTheme();
}
function renderEditor() {
  renderPages();
  renderSelection();
  $('#name-label').hidden = !editable();
  $('#draft-slots').hidden = !editable();
  $('#monitor-preview').hidden = editable();
  if (editable()) {
    $('#page-name').value = page().name;
    renderSlots();
  } else {
    refreshDraft();
  }
  renderInspector();
}

function encoded(value) {
  const bytes = new TextEncoder().encode(JSON.stringify(value));
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function refreshDraft() {
  if (!config) return;
  if (!editable()) {
    $('#draft-frame').src = '/api/render?type=deck&panel='+encodeURIComponent(selectedPanel)+'&v='+Date.now();
    return;
  }
  const current = page();
  const theme = {preset: current.theme || 'neon', ...current.palette};
  const stamp = Date.now();
  $('#strip-preview').src = '/api/render?type=strip&page='+selectedPage+'&cfg='+
    encoded({metrics: current.strip, theme: current.theme, palette: current.palette})+'&v='+stamp;
  for (const [kind, items] of [['key', current.keys], ['dial', current.dials]]) {
    $('#'+kind+'s').querySelectorAll('.slot').forEach((slot, index) => {
      const item = items[index];
      slot.querySelector('img').src = '/api/render?type='+kind+'&page='+selectedPage+'&i='+index+
        '&cfg='+encoded({...item, theme})+'&v='+stamp;
      slot.querySelector('small').textContent = (index + 1) + ' · ' + slotName(item);
    });
  }
}
function scheduleDraft() {
  clearTimeout(draftTimer);
  draftTimer = setTimeout(refreshDraft, 160);
}
async function updateLive() {
  try {
    const snapshot = await json('/api/snapshot');
    const deck = snapshot.deck || {};
    const nextHardware = deck.backend === 'real' ? {page: deck.page, panel_id: deck.panel_id} : null;
    if (nextHardware?.page !== hardwarePage?.page || nextHardware?.panel_id !== hardwarePage?.panel_id) {
      hardwarePage = nextHardware;
      if (!drag) renderPages();
    }
    const real = deck.backend === 'real';
    const online = snapshot.values['eng.online'];
    $('#connection').dataset.online = String(real && online !== false);
    $('#connection').textContent = !real ? 'Physical deck unavailable' :
      online === false ? 'Deck connected · Inference offline' : 'Physical deck connected';
    $('#previous').textContent = deck.previous ? '← ' + deck.previous : '';
    $('#current').textContent = deck.page || '';
    $('#next').textContent = deck.next ? deck.next + ' →' : '';
    $('#live-settings').textContent = real ? [deck.theme_label, deck.brightness+'% brightness',
      deck.window/60+' min history', deck.mode].filter(Boolean).join(' · ') : '';
    $('#no-frame').hidden = real && Boolean(liveURL);
    $('#live-frame').hidden = !real || !liveURL;
    if (!real) return;
    const response = await fetch('/api/live-frame', {
      cache: 'no-store', headers: liveTag ? {'If-None-Match': liveTag} : {}
    });
    if (response.status === 304) return;
    if (!response.ok) throw new Error('Frame unavailable');
    const nextURL = URL.createObjectURL(await response.blob());
    const oldURL = liveURL;
    liveURL = nextURL;
    liveTag = response.headers.get('ETag');
    $('#live-frame').src = liveURL;
    $('#live-frame').hidden = false;
    $('#no-frame').hidden = true;
    if (oldURL) URL.revokeObjectURL(oldURL);
  } catch {
    $('#connection').dataset.online = 'false';
    $('#connection').textContent = 'Live connection interrupted';
  }
}
async function startLive() {
  if (!document.hidden) await updateLive();
  setTimeout(startLive, 900);
}
async function init() {
  [config, catalog, panels] = await Promise.all([
    json('/api/config'), json('/api/catalog'), json('/api/panels')
  ]);
  saved = draft();
  selectedPage = 0;
  $('#restore-panels').onclick = () => {
    delete config.hidden_panels;
    changed();
    renderEditor();
  };
  $('#cancel-remove').onclick = () => $('#remove-dialog').close();
  $('#confirm-remove').onclick = () => {
    $('#remove-dialog').close();
    pendingRemoval?.();
  };
  $('#page-name').oninput = event => {
    page().name = event.target.value;
    changed();
    renderPages();
    renderSelection();
  };
  $('#move-up').onclick = () => movePage(selectedPage, selectedPage - 1);
  $('#move-down').onclick = () => movePage(selectedPage, selectedPage + 1);
  $('#edit-strip').onclick = () => { selection = {kind: 'strip'}; renderSlots(); renderInspector(); };
  $('#add-page').onclick = () => {
    const copied = structuredClone(page());
    let number = config.pages.length + 1;
    while (config.pages.some(item => item.name === 'Page ' + number)) number++;
    copied.name = 'Page ' + number;
    config.pages.push(copied);
    changed();
    selectPage(config.pages.length - 1);
    $('#page-name').focus();
    $('#page-name').select();
  };
  $('#save').onclick = async () => {
    if (config.pages.some(item => !item.name.trim())) {
      setStatus('Every page needs a name');
      return;
    }
    const body = draft();
    saving = true;
    setStatus('Saving…');
    try {
      await json('/api/config', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body});
      saved = body;
      setStatus(dirty() ? 'Unsaved changes' : 'Layout saved');
    } catch (error) {
      setStatus('Could not save: ' + error.message);
    } finally {
      saving = false;
      $('#save').disabled = !dirty();
    }
  };
  window.addEventListener('beforeunload', event => {
    if (!dirty()) return;
    event.preventDefault();
    event.returnValue = '';
  });
  $('#editor').hidden = false;
  renderEditor();
  setStatus('Layout saved');
  startLive();
  setInterval(() => { if (!document.hidden) refreshDraft(); }, 4000);
}
init().catch(error => { $('#status').textContent = 'Could not load editor: ' + error.message; });

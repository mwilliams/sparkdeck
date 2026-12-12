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
let hardwarePage = null, pendingRemoval = null;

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
const missingDefaults = () => panels.filter(template =>
  !config.pages.some(item => item.panel_id === template.panel_id));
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
  renderEditor();
}
function renderPages() {
  const list = $('#page-list');
  list.replaceChildren();
  config.pages.forEach((item, index) => {
    const row = document.createElement('li');
    const active = index === selectedPage;
    const onDeck = hardwarePage && (hardwarePage.panel_id ?
      hardwarePage.panel_id === item.panel_id : hardwarePage.page === item.name && !item.panel_id);
    const select = button('', () => selectPage(index), 'page-select');
    const grip = document.createElement('span');
    grip.className = 'grip';
    grip.setAttribute('aria-hidden', 'true');
    const title = document.createElement('strong');
    title.textContent = item.name || 'Untitled page';
    const state = document.createElement('small');
    state.textContent = [active && 'Editing', onDeck && 'On deck'].filter(Boolean).join(' · ');
    state.hidden = !state.textContent;
    if (active) select.setAttribute('aria-current', 'page');
    select.append(grip, title, state);
    row.append(select);
    wireDrag(row, 'page', index, movePage);
    list.append(row);
  });
  $('#move-up').disabled = selectedPage === 0;
  $('#move-down').disabled = selectedPage === config.pages.length - 1;
  $('#restore-panels').disabled = missingDefaults().length === 0;
}
function confirmRemoval() {
  if (config.pages.length <= 1) return;
  const dialog = $('#remove-dialog');
  $('#remove-title').textContent = 'Remove ' + (page().name || 'Untitled page') + '?';
  $('#remove-description').textContent = 'This page will be removed from the deck when you save.';
  const index = selectedPage;
  pendingRemoval = () => {
    config.pages.splice(index, 1);
    changed();
    selectPage(Math.min(index, config.pages.length - 1));
  };
  dialog.showModal();
}
function renderSelection() {
  $('#selection-kind').textContent = 'Editing · ' + (selectedPage + 1) + ' of ' + config.pages.length;
  $('#selection-title').textContent = page().name || 'Untitled page';
  $('#selection-help').textContent = 'Select a key or gauge to edit it. Use Page theme to change colors.';
  const remove = $('#remove-page');
  remove.disabled = config.pages.length <= 1;
  remove.title = remove.disabled ? 'Keep at least one page' : '';
  remove.onclick = confirmRemoval;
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
  heading(target, 'Bottom-row metrics');
  const items = page().strip;
  const list = document.createElement('ol');
  list.className = 'strip-metrics';
  items.forEach((metric, index) => {
    const row = document.createElement('li');
    const position = document.createElement('span');
    position.className = 'strip-position';
    position.textContent = String(index + 1);
    position.setAttribute('aria-hidden', 'true');
    const picker = metricSelect(metric, value => {
      items[index] = value;
      changed();
    });
    picker.setAttribute('aria-label', 'Metric ' + (index + 1));
    const remove = button('×', () => {
      items.splice(index, 1);
      changed();
      renderInspector();
      const pickers = $('#inspector').querySelectorAll('.strip-metrics select');
      (pickers[Math.min(index, pickers.length - 1)] || $('#add-strip-metric')).focus();
    }, 'outline secondary strip-remove');
    remove.setAttribute('aria-label', 'Remove metric ' + (index + 1));
    remove.title = 'Remove metric ' + (index + 1);
    row.append(position, picker, remove);
    list.append(row);
  });
  target.append(list);
  const actions = document.createElement('div');
  actions.className = 'actions strip-actions';
  const add = button('＋ Add metric', () => {
    items.push('sys.cpu');
    changed();
    renderInspector();
    $('#inspector .strip-metrics li:last-child select').focus();
  });
  add.id = 'add-strip-metric';
  add.disabled = items.length >= 8;
  actions.append(add);
  target.append(actions);
}
function editSlot(target, {kind, index}) {
  const items = page()[kind + 's'];
  const item = items[index];
  heading(target, (kind === 'key' ? 'Key ' : 'Dial ') + (index + 1));
  const metric = catalog.metrics.find(entry => entry.id === item.metric);
  target.append(field('Metric', metricSelect(item.metric, v => {
    itemUpdate(item, 'metric', v);
    renderSlots();
    renderInspector();
  })));
  if (kind === 'key') {
    target.append(field('Style', selectField(
      [...new Set([...(metric?.styles || catalog.key_styles),item.style || "number"])]
        .map(style => [style, style[0].toUpperCase() + style.slice(1)]),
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
    if (['bar', 'ring', 'heatmap', 'segments', 'needle', 'fill'].includes(item.style)) {
      const range = document.createElement('div');
      range.className = 'pair';
      for (const [key, label] of [['lo', 'Minimum'], ['hi', 'Maximum']]) {
        range.append(field(label, inputField('number', item[key] ?? '', v => {
          itemUpdate(item, key, v === '' ? '' : Number(v));
        }, {step: 'any'})));
      }
      target.append(range);
    }
    if (metric?.kind === 'num') {
      const limits = document.createElement('div');
      limits.className = 'pair';
      for (const [key, label, fallback] of [['warn', 'Yellow threshold', metric.warn],
                                           ['critical', 'Red threshold', metric.alert]]) {
        limits.append(field(label, inputField('number', item[key] ?? '', value => {
          itemUpdate(item, key, value === '' ? '' : Number(value));
        }, {step: 'any', placeholder: fallback ?? 'Auto'})));
      }
      target.append(limits);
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
  if (selection) {
    if (selection.kind === 'strip') editStrip(section());
    else editSlot(section(), selection);
  }
  renderTheme();
}
function renderEditor() {
  renderPages();
  renderSelection();
  $('#page-name').value = page().name;
  renderSlots();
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
  const current = page();
  const theme = {preset: current.theme || 'neon', ...current.palette};
  const stamp = Date.now();
  const navigation = [-1, 0, 1].map(offset => {
    const count = config.pages.length;
    return config.pages[(selectedPage + offset + count) % count].name || 'Untitled page';
  });
  $('#strip-context').textContent = 'Draft for '+navigation[1]+'. The bottom row is configurable.';
  $('#strip-preview').src = '/api/render?type=strip&page='+selectedPage+'&cfg='+encoded({
    strip: current.strip, dials: current.dials, theme: current.theme,
    palette: current.palette, navigation
  })+'&v='+stamp;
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
    $('#previous').textContent = real ? deck.previous : '';
    $('#current').textContent = real ? deck.page : 'No deck connected';
    $('#next').textContent = real ? deck.next : '';
    $('#page-position').textContent = real ? 'Current page · '+(deck.page_index+1)+' of '+deck.page_count : 'Current page';
    $('#deck-prev').disabled = $('#deck-next').disabled = !real || deck.page_count < 2;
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
    $('#deck-prev').disabled = $('#deck-next').disabled = true;
  }
}
async function stepDeck(step) {
  try {
    await json('/api/deck/page', {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({step})
    });
    $('#deck-action').textContent = '';
  } catch (error) {
    $('#deck-action').textContent = 'Could not change page: ' + error.message;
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
    config.pages.push(...structuredClone(missingDefaults()));
    changed();
    renderEditor();
  };
  $('#deck-prev').onclick = () => stepDeck(-1);
  $('#deck-next').onclick = () => stepDeck(1);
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
    delete copied.panel_id;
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

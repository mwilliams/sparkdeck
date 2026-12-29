'use strict';

const $ = selector => document.querySelector(selector);
const presets = {
  neon: {name: 'Neon Grid', panel: '#0b131e', border: '#244b63', accent: '#38e7f7', detail: '#e944c8'},
  amber: {name: 'Amber Terminal', panel: '#1a140d', border: '#4c361a', accent: '#ffc45c', detail: '#d59346'},
  glacier: {name: 'Glacier', panel: '#0c1421', border: '#2d4368', accent: '#a7d0ff', detail: '#7884ff'}
};
const paletteLabels = {panel: 'Background', border: 'Border', accent: 'Accent', detail: 'Corner detail'};
const styleLabels = {
  number: 'Number', bar: 'Bar', ring: 'Ring', sparkline: 'Sparkline', status: 'Status',
  text: 'Text', split: 'Split metric', heatmap: 'Heatmap', uptime: 'Uptime',
  segments: 'Segments', needle: 'Needle', fill: 'Fill'
};
const kindLabels = {key: 'Key', dial: 'Dial', strip: 'Touch strip', page: 'Page settings', catalog: 'Catalog widget'};
let config, catalog, panels, defaults;
let selectedPage = 0, selection = null, selectedMetric = null;
let saved = '', saving = false, drag = null, draftTimer, liveTag, liveURL, hardwarePage = null;
let catalogQuery = '', catalogGroup = 'all', confirmAction = null, liveTimer = null;

async function json(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || `HTTP ${response.status}`);
  }
  return response.json();
}
function node(tag, attributes = {}, children = []) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key === 'class') element.className = value;
    else if (key === 'text') element.textContent = value;
    else if (key === 'htmlFor') element.htmlFor = value;
    else if (key === 'checked' || key === 'disabled' || key === 'selected') element[key] = Boolean(value);
    else if (key.startsWith('on') && typeof value === 'function') element[key] = value;
    else if (value !== null && value !== undefined) element.setAttribute(key, value);
  }
  for (const child of Array.isArray(children) ? children : [children]) {
    if (child) element.append(child.nodeType ? child : document.createTextNode(child));
  }
  return element;
}
function button(text, action, className = 'button button-quiet') {
  return node('button', {type: 'button', class: className, text, onclick: action});
}
function field(labelText, control, hint) {
  control.setAttribute('aria-label', labelText);
  return node('label', {class: 'field'}, [labelText, control, hint ? node('span', {class: 'field-hint', text: hint}) : null]);
}
function section(title, children) {
  return node('section', {class: 'inspector-section'}, [node('h4', {text: title}), ...children]);
}
function clone(value) { return structuredClone(value); }
const draft = () => JSON.stringify(config);
const dirty = () => draft() !== saved;
const page = () => config.pages[selectedPage];
const metricById = id => catalog.metrics.find(metric => metric.id === id);
const missingDefaults = () => panels.filter(template => !config.pages.some(item => item.panel_id === template.panel_id));

function validateLayout(layout) {
  const errors = [];
  if (!layout || !Array.isArray(layout.pages) || !layout.pages.length) return ['Layout needs at least one page.'];
  if (layout.pages.length > 32) errors.push('A deck can have at most 32 pages.');
  const names = new Set();
  layout.pages.forEach((item, pageIndex) => {
    const where = `Page ${pageIndex + 1}`;
    if (!item || typeof item.name !== 'string' || !item.name.trim()) errors.push(`${where} needs a name.`);
    else if (names.has(item.name)) errors.push(`${where} has a duplicate name.`);
    else names.add(item.name);
    if (item.name?.length > 60) errors.push(`${where} name is too long.`);
    for (const [kind, count] of [['keys', 8], ['dials', 4]]) {
      if (!Array.isArray(item[kind]) || item[kind].length !== count) errors.push(`${where} needs exactly ${count} ${kind}.`);
      else item[kind].forEach((widget, index) => {
        if (!widget || !metricById(widget.metric)) errors.push(`${where} ${kind.slice(0, -1)} ${index + 1} has an unknown metric.`);
        if (kind === 'keys' && widget && !catalog.key_styles.includes(widget.style || 'number')) errors.push(`${where} key ${index + 1} has an unknown style.`);
      });
    }
    if (!Array.isArray(item.strip) || item.strip.length > 8) errors.push(`${where} touch strip needs 0–8 metrics.`);
    else item.strip.forEach(metric => { if (!metricById(metric)) errors.push(`${where} touch strip has an unknown metric.`); });
  });
  const brightness = layout.brightness ?? 90;
  if (typeof brightness !== 'number' || brightness < 10 || brightness > 100) errors.push('Brightness must be between 10 and 100.');
  return errors;
}
function setStatus(message, state = '') {
  const status = $('#status');
  status.textContent = message;
  status.dataset.state = state;
  $('#save').disabled = saving || !dirty() || validateLayout(config).length > 0;
}
function changed() {
  const errors = validateLayout(config);
  setStatus(errors.length ? errors[0] : 'Unsaved changes', errors.length ? 'error' : '');
  scheduleDraft();
}
function addOption(select, value, label) { select.add(new Option(label, value)); }
function selectField(entries, value, update) {
  const select = node('select');
  entries.forEach(([id, label]) => addOption(select, id, label));
  select.value = value;
  select.onchange = () => update(select.value);
  return select;
}
function inputField(type, value, update, options = {}) {
  const input = node('input', {type, value: value ?? '', ...options});
  input.oninput = () => update(input.value);
  return input;
}
function metricSelect(value, update) {
  const select = node('select');
  const groups = new Map();
  for (const metric of catalog.metrics) {
    if (!groups.has(metric.group)) {
      const group = node('optgroup', {label: metric.group});
      groups.set(metric.group, group);
      select.append(group);
    }
    groups.get(metric.group).append(new Option(metric.label + (metric.unit ? ` (${metric.unit})` : ''), metric.id));
  }
  if (value && !metricById(value)) addOption(select, value, value);
  select.value = value;
  select.onchange = () => update(select.value);
  return select;
}
function slotName(item) {
  return item.label || metricById(item.metric)?.label || item.metric;
}
function itemUpdate(item, name, value) {
  if (value === '') delete item[name];
  else item[name] = value;
  changed();
}
function defaultStyle(metric) {
  if (metric.id === 'eng.online') return 'uptime';
  if (metric.kind === 'bool') return 'status';
  if (metric.kind === 'text') return 'text';
  return metric.styles.includes('number') ? 'number' : metric.styles[0];
}
function normalizedLayout(input) {
  const result = clone(input);
  result.layout_version = 2;
  result.brightness ??= 90;
  result.swipe ??= true;
  result.pages = result.pages.map(item => ({
    ...item,
    keys: Array.isArray(item.keys) ? item.keys : Array.from({length: 8}, () => ({metric: 'sys.cpu', style: 'number'})),
    dials: Array.isArray(item.dials) ? item.dials : Array.from({length: 4}, () => ({metric: 'sys.cpu'})),
    strip: Array.isArray(item.strip) ? item.strip : ['sys.cpu', 'sys.gpu', 'sys.mem']
  }));
  return result;
}

function setDrag(event, value) {
  drag = value;
  event.dataTransfer.effectAllowed = value.type === 'page' ? 'move' : 'copyMove';
  event.dataTransfer.setData('application/x-sparkdeck', JSON.stringify(value));
  event.dataTransfer.setData('text/plain', value.type === 'catalog' ? value.metric : String(value.index ?? ''));
}
function canDrop(target) {
  if (!drag) return false;
  if (target.type === 'page') return drag.type === 'page';
  if (target.type === 'slot') return drag.type === 'catalog' || drag.type === 'slot' && drag.kind === target.kind;
  if (target.type === 'strip') return drag.type === 'catalog' || drag.type === 'strip';
  return false;
}
function wireDrag(element, target) {
  if (target.type === 'catalog') {
    element.draggable = true;
    element.ondragstart = event => setDrag(event, {type: 'catalog', metric: target.metric});
  } else if (target.type === 'page' || target.type === 'slot' || target.type === 'strip') {
    element.draggable = true;
    element.ondragstart = event => setDrag(event, target);
  }
  element.ondragover = event => {
    if (!canDrop(target)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = drag.type === 'catalog' ? 'copy' : 'move';
    element.classList.add('drop-target');
  };
  element.ondragleave = () => element.classList.remove('drop-target');
  element.ondrop = event => {
    element.classList.remove('drop-target');
    if (!canDrop(target)) return;
    event.preventDefault();
    const source = drag;
    drag = null;
    if (target.type === 'page' && source.type === 'page') movePage(source.index, target.index);
    if (target.type === 'slot') {
      if (source.type === 'catalog') addMetric(source.metric, target.kind, target.index);
      else if (source.type === 'slot' && source.kind === target.kind) swapSlots(source.kind, source.index, target.index);
    }
    if (target.type === 'strip') {
      if (source.type === 'catalog') addMetric(source.metric, 'strip', target.index);
      else if (source.type === 'strip') moveStrip(source.index, target.index);
    }
  };
  element.ondragend = () => { drag = null; document.querySelectorAll('.drop-target').forEach(item => item.classList.remove('drop-target')); };
}
function movePage(from, to) {
  if (to < 0 || to >= config.pages.length || from === to) return;
  const active = page();
  const [moving] = config.pages.splice(from, 1);
  config.pages.splice(to, 0, moving);
  selectedPage = config.pages.indexOf(active);
  selection = null;
  changed();
  renderAll();
}
function selectPage(index) {
  selectedPage = index;
  selection = null;
  selectedMetric = null;
  renderAll();
}
function renderPages() {
  const list = $('#page-list');
  list.replaceChildren();
  config.pages.forEach((item, index) => {
    const active = index === selectedPage;
    const onDeck = hardwarePage && (hardwarePage.panel_id ? hardwarePage.panel_id === item.panel_id : hardwarePage.page === item.name && !item.panel_id);
    const select = node('button', {type: 'button', class: 'page-select', 'aria-current': active ? 'page' : null, onclick: () => selectPage(index)}, [
      node('span', {class: 'page-number', text: String(index + 1).padStart(2, '0')}),
      node('span', {}, [node('strong', {text: item.name || 'Untitled page'}), node('small', {text: [active && 'Editing', onDeck && 'On deck'].filter(Boolean).join(' · ')})])
    ]);
    const row = node('li', {}, [select]);
    wireDrag(row, {type: 'page', index});
    list.append(row);
  });
  $('#page-count').textContent = `(${config.pages.length})`;
  $('#move-up').disabled = selectedPage === 0;
  $('#move-down').disabled = selectedPage === config.pages.length - 1;
  $('#remove-page').disabled = config.pages.length <= 1;
  $('#remove-page').title = config.pages.length <= 1 ? 'Keep at least one page' : '';
  $('#restore-panels').disabled = missingDefaults().length === 0;
  $('#add-page').disabled = config.pages.length >= 32;
}
function swapSlots(kind, from, to) {
  const items = page()[kind + 's'];
  if (to < 0 || to >= items.length || from === to) return;
  [items[from], items[to]] = [items[to], items[from]];
  selection = {kind, index: to};
  changed();
  renderAll();
}
function moveStrip(from, to) {
  const items = page().strip;
  if (to < 0 || to >= items.length || from === to) return;
  const [moving] = items.splice(from, 1);
  items.splice(to, 0, moving);
  selection = {kind: 'strip', index: to};
  changed();
  renderAll();
}
function addMetric(metricId, destination, index = null) {
  const metric = metricById(metricId);
  if (!metric) return;
  const current = page();
  if (destination === 'key') {
    const at = index ?? (selection?.kind === 'key' ? selection.index : 0);
    current.keys[at] = {metric: metricId, style: defaultStyle(metric)};
    selection = {kind: 'key', index: at};
  } else if (destination === 'dial') {
    const at = index ?? (selection?.kind === 'dial' ? selection.index : 0);
    current.dials[at] = {metric: metricId};
    selection = {kind: 'dial', index: at};
  } else if (destination === 'strip') {
    if (current.strip.length >= 8) {
      setStatus('Touch strip is full. Remove a metric first.', 'error');
      return;
    }
    const at = index ?? current.strip.length;
    current.strip.splice(at, 0, metricId);
    selection = {kind: 'strip', index: at};
  }
  selectedMetric = metricId;
  changed();
  renderAll();
}
function slot(kind, item, index) {
  const target = node('button', {type: 'button', class: 'slot', 'aria-pressed': String(selection?.kind === kind && selection.index === index), 'aria-label': `${kindLabels[kind]} ${index + 1}: ${slotName(item)}`}, [
    node('img', {alt: '', draggable: 'false'}),
    node('span', {class: 'slot-caption'}, [node('span', {class: 'slot-position', text: String(index + 1)}), node('span', {text: slotName(item)})])
  ]);
  target.onclick = () => { selection = {kind, index}; selectedMetric = item.metric; renderSlots(); renderInspector(); renderCatalog(); };
  wireDrag(target, {type: 'slot', kind, index});
  return target;
}
function renderSlots() {
  for (const [kind, items] of [['key', page().keys], ['dial', page().dials]]) {
    $(`#${kind}s`).replaceChildren(...items.map((item, index) => slot(kind, item, index)));
  }
  const strip = $('#strip-editor');
  strip.replaceChildren();
  $('#strip-count').textContent = `${page().strip.length}/8`;
  if (!page().strip.length) strip.append(node('p', {class: 'strip-empty', text: 'No touch-strip metrics. Add one from the catalog.'}));
  page().strip.forEach((metricId, index) => {
    const item = node('div', {class: 'strip-item'}, [
      node('span', {class: 'grip', 'aria-hidden': 'true', text: '⠿'}),
      metricSelect(metricId, value => { page().strip[index] = value; changed(); renderInspector(); }),
      button('↑', () => moveStrip(index, index - 1), 'icon-button'),
      button('×', () => { page().strip.splice(index, 1); selection = {kind: 'strip', index: Math.min(index, page().strip.length)}; changed(); renderAll(); }, 'icon-button')
    ]);
    item.querySelectorAll('button')[0].setAttribute('aria-label', `Move touch strip metric ${index + 1} earlier`);
    item.querySelectorAll('button')[0].disabled = index === 0;
    item.querySelectorAll('button')[1].setAttribute('aria-label', `Remove touch strip metric ${index + 1}`);
    item.querySelector('select').setAttribute('aria-label', `Touch strip metric ${index + 1}`);
    item.onclick = event => { if (event.target.tagName !== 'SELECT' && event.target.tagName !== 'BUTTON') { selection = {kind: 'strip', index}; renderInspector(); } };
    wireDrag(item, {type: 'strip', index});
    strip.append(item);
  });
  refreshDraft();
}
function renderTheme(target) {
  const current = page();
  const preset = current.theme in presets ? current.theme : 'neon';
  const colors = node('div', {class: 'swatches'});
  for (const [color, label] of Object.entries(paletteLabels)) {
    const value = current.palette?.[color] || presets[preset][color];
    colors.append(field(label, inputField('color', value, updated => {
      current.palette ??= {};
      current.palette[color] = updated;
      changed();
      refreshDraft();
    })));
  }
  target.append(section('Page appearance', [
    field('Theme preset', selectField(Object.entries(presets).map(([id, values]) => [id, values.name]), preset, value => {
      current.theme = value;
      delete current.palette;
      changed();
      renderInspector();
      refreshDraft();
    })),
    colors,
    button('Reset page colors', () => { delete current.palette; changed(); renderInspector(); refreshDraft(); })
  ]));
  target.append(section('Deck behavior', [
    field('Brightness', inputField('number', config.brightness ?? 90, value => {
      config.brightness = Number(value);
      changed();
    }, {min: 10, max: 100, step: 1})),
    node('label', {class: 'field'}, [node('span', {}, [node('input', {type: 'checkbox', checked: config.swipe !== false, style: 'width: 18px; min-height: 18px; margin-right: 8px;'}), 'Animate page changes'])])
  ]));
  // Keep the checkbox's change handler separate from the generic input helper.
  const checkbox = target.querySelector('input[type="checkbox"]');
  checkbox.onchange = () => { config.swipe = checkbox.checked; changed(); };
}
function editSlot(target, {kind, index}) {
  const items = page()[kind + 's'];
  const item = items[index];
  const metric = metricById(item.metric);
  target.append(section(`${kindLabels[kind]} ${index + 1}`, [
    field('Metric', metricSelect(item.metric, value => {
      item.metric = value;
      if (kind === 'key' && !metricById(value).styles.includes(item.style || 'number')) item.style = defaultStyle(metricById(value));
      changed();
      renderAll();
    })),
    node('p', {class: 'pane-help', text: `${metric?.group || 'Metric'} · ${metric?.vtype || 'value'} · ${metric?.kind === 'num' ? 'numeric' : metric?.kind}`})
  ]));
  if (kind === 'key') {
    const styles = [...new Set([...(metric?.styles || catalog.key_styles), item.style || 'number'])];
    target.append(section('Display', [
      field('Style', selectField(styles.map(style => [style, styleLabels[style] || style]), item.style || 'number', value => {
        itemUpdate(item, 'style', value);
        renderInspector();
        refreshDraft();
      })),
      field('Label', inputField('text', item.label || '', value => itemUpdate(item, 'label', value), {maxLength: 60}), 'Optional override; leave blank to use the metric name.'),
      field('Value override', inputField('text', item.text || '', value => itemUpdate(item, 'text', value), {maxLength: 120}), 'Optional fixed text instead of the live value.')
    ]));
    if (item.style === 'split') {
      target.append(section('Second metric', [field('Secondary metric', metricSelect(item.secondary || 'sys.gpupower', value => itemUpdate(item, 'secondary', value)))]));
    }
    if (['bar', 'ring', 'heatmap', 'segments', 'needle', 'fill'].includes(item.style)) {
      const range = node('div', {class: 'field-row'});
      for (const [key, label] of [['lo', 'Minimum'], ['hi', 'Maximum']]) {
        range.append(field(label, inputField('number', item[key] ?? '', value => itemUpdate(item, key, value === '' ? '' : Number(value)), {step: 'any', placeholder: metric?.[key] ?? ''})));
      }
      target.append(section('Scale', [range]));
    }
    if (metric?.kind === 'num') {
      const limits = node('div', {class: 'field-row'});
      for (const [key, label, fallback] of [['warn', 'Warning', metric.warn], ['critical', 'Critical', metric.alert]]) {
        limits.append(field(label, inputField('number', item[key] ?? '', value => itemUpdate(item, key, value === '' ? '' : Number(value)), {step: 'any', placeholder: fallback ?? 'Auto'})));
      }
      target.append(section('Thresholds', [limits, node('p', {class: 'field-hint', text: 'Colors change as live values cross these limits.'})]));
    }
    const position = selectField([['', 'Choose a position'], ...items.flatMap((_, i) => i === index ? [] : [[String(i), `Key ${i + 1}`]])], '', to => { if (to !== '') swapSlots('key', index, Number(to)); });
    target.append(section('Position', [field('Swap with key', position)]));
  }
  target.append(section('Color', [
    field('Metric color override', inputField('color', item.color || '#3898ec', value => itemUpdate(item, 'color', value))),
    button('Use automatic color', () => { itemUpdate(item, 'color', ''); renderInspector(); refreshDraft(); })
  ]));
}
function editStripItem(target, index) {
  const metricId = page().strip[index];
  if (!metricId) return;
  target.append(section(`Touch strip · ${index + 1}`, [
    field('Metric', metricSelect(metricId, value => { page().strip[index] = value; changed(); renderAll(); })),
    node('div', {class: 'inspector-actions'}, [
      button('Move earlier', () => moveStrip(index, index - 1), 'button button-quiet'),
      button('Move later', () => moveStrip(index, index + 1), 'button button-quiet'),
      button('Remove', () => { page().strip.splice(index, 1); changed(); renderAll(); }, 'button button-quiet danger-text')
    ])
  ]));
}
function editCatalog(target, metricId) {
  const metric = metricById(metricId);
  if (!metric) return;
  target.append(section(metric.label, [
    node('p', {class: 'pane-help', text: `${metric.id} · ${metric.group} · ${metric.vtype}`}),
    node('div', {class: 'inspector-actions'}, [
      button('Add to key', () => addMetric(metricId, 'key'), 'button'),
      button('Add to dial', () => addMetric(metricId, 'dial'), 'button button-quiet'),
      button('Add to strip', () => addMetric(metricId, 'strip'), 'button button-quiet')
    ]),
    node('p', {class: 'field-hint', text: 'Adding to a key or dial replaces the current selection, or position 1 when none is selected.'})
  ]));
}
function renderInspector() {
  const target = $('#inspector');
  target.replaceChildren();
  $('#inspector-title').textContent = selection ? kindLabels[selection.kind] || 'Inspector' : 'Page settings';
  if (selection?.kind === 'key' || selection?.kind === 'dial') editSlot(target, selection);
  else if (selection?.kind === 'strip') editStripItem(target, selection.index);
  else if (selection?.kind === 'catalog') editCatalog(target, selection.metric);
  else renderTheme(target);
  if (!selection) {
    const empty = $('#empty-inspector-template').content.cloneNode(true);
    // Page settings are the useful default inspector; the template remains for
    // keyboard users who explicitly ask for the getting-started help.
    void empty;
  }
}
function renderCanvas() {
  $('#selection-kind').textContent = `Page ${selectedPage + 1} of ${config.pages.length}`;
  $('#page-title').textContent = page().name || 'Untitled page';
  $('#page-name').value = page().name;
  renderSlots();
}
function renderCatalog() {
  const query = catalogQuery.trim().toLowerCase();
  const metrics = catalog.metrics.filter(metric =>
    (catalogGroup === 'all' || metric.group === catalogGroup) &&
    (!query || `${metric.label} ${metric.id} ${metric.group}`.toLowerCase().includes(query))
  );
  $('#catalog-count').textContent = String(metrics.length);
  const list = $('#catalog-list');
  list.replaceChildren();
  if (!metrics.length) {
    list.append(node('p', {class: 'catalog-empty', text: 'No widgets match this search.'}));
    return;
  }
  for (const metric of metrics) {
    const item = node('button', {type: 'button', class: 'catalog-item', 'aria-pressed': String(selectedMetric === metric.id), 'aria-label': `Select ${metric.label} widget`}, [
      node('span', {}, [node('strong', {text: metric.label}), node('small', {text: metric.id})]),
      node('span', {class: 'catalog-kind', text: metric.group})
    ]);
    item.onclick = () => { selectedMetric = metric.id; selection = {kind: 'catalog', metric: metric.id}; renderInspector(); renderCatalog(); };
    wireDrag(item, {type: 'catalog', metric: metric.id});
    list.append(item);
  }
}
function renderAll() {
  renderPages();
  renderCanvas();
  renderInspector();
  renderCatalog();
  setStatus(dirty() ? 'Unsaved changes' : 'Layout saved', dirty() ? '' : 'saved');
  refreshDraft();
}
function renderLiveState() {
  if (!config) return;
  renderPages();
}

function encoded(value) {
  const bytes = new TextEncoder().encode(JSON.stringify(value));
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
function refreshDraft() {
  if (!config || !page()) return;
  const current = page();
  const theme = {preset: current.theme || 'neon', ...current.palette};
  const stamp = Date.now();
  const pageConfig = clone(current);
  pageConfig.theme = current.theme || 'neon';
  $('#deck-preview').src = `/api/render?type=deck&page=${selectedPage}&cfg=${encoded(pageConfig)}&v=${stamp}`;
  for (const [kind, items] of [['key', current.keys], ['dial', current.dials]]) {
    $(`#${kind}s`).querySelectorAll('.slot').forEach((element, index) => {
      const item = items[index];
      element.querySelector('img').src = `/api/render?type=${kind}&page=${selectedPage}&i=${index}&cfg=${encoded({...item, theme})}&v=${stamp}`;
      element.querySelector('.slot-caption span:last-child').textContent = slotName(item);
      element.setAttribute('aria-label', `${kindLabels[kind]} ${index + 1}: ${slotName(item)}`);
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
      if (!drag && !dirty()) renderLiveState();
    }
    const real = deck.backend === 'real';
    const online = snapshot.values['eng.online'];
    $('#connection').dataset.online = String(real && online !== false);
    $('#connection').textContent = !real ? 'Physical deck unavailable' : online === false ? 'Deck connected · Inference offline' : 'Physical deck connected';
    $('#current').textContent = real ? deck.page : 'No deck connected';
    $('#page-position').textContent = real ? `Current page · ${deck.page_index + 1} of ${deck.page_count}` : 'Current page';
    $('#deck-prev').disabled = $('#deck-next').disabled = !real || deck.page_count < 2;
    $('#live-settings').textContent = real ? [deck.theme_label, `${deck.brightness}% brightness`, `${deck.window / 60} min history`, deck.mode].filter(Boolean).join(' · ') : '';
    $('#no-frame').hidden = real && Boolean(liveURL);
    $('#live-frame').hidden = !real || !liveURL;
    if (!real) return;
    const response = await fetch('/api/live-frame', {cache: 'no-store', headers: liveTag ? {'If-None-Etag': liveTag, 'If-None-Match': liveTag} : {}});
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
    await json('/api/deck/page', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({step})});
    $('#deck-action').textContent = '';
  } catch (error) { $('#deck-action').textContent = `Could not change page: ${error.message}`; }
}
async function startLive() {
  if (!document.hidden) await updateLive();
  liveTimer = setTimeout(startLive, 900);
}

function uniquePageName(base) {
  let name = base;
  let number = 2;
  while (config.pages.some(item => item.name === name)) name = `${base} ${number++}`;
  return name;
}
function addPage() {
  if (config.pages.length >= 32) return;
  const next = clone(defaults.pages[0]);
  delete next.panel_id;
  next.name = uniquePageName(`Page ${config.pages.length + 1}`);
  config.pages.push(next);
  selectedPage = config.pages.length - 1;
  selection = null;
  changed();
  renderAll();
  $('#page-name').focus();
  $('#page-name').select();
}
function duplicatePage() {
  if (config.pages.length >= 32) return;
  const copy = clone(page());
  delete copy.panel_id;
  copy.name = uniquePageName(`${page().name} copy`);
  config.pages.splice(selectedPage + 1, 0, copy);
  selectedPage += 1;
  selection = null;
  changed();
  renderAll();
}
function confirm(title, description, label, action) {
  $('#confirm-title').textContent = title;
  $('#confirm-description').textContent = description;
  $('#confirm-action').textContent = label;
  confirmAction = action;
  $('#confirm-dialog').showModal();
}
function removePage() {
  if (config.pages.length <= 1) return;
  const index = selectedPage;
  confirm(`Remove ${page().name}?`, 'This page will be removed from the deck when you save. Your other pages are unchanged.', 'Remove page', () => {
    config.pages.splice(index, 1);
    selectedPage = Math.min(index, config.pages.length - 1);
    selection = null;
    changed();
    renderAll();
  });
}
function exportLayout() {
  const blob = new Blob([JSON.stringify(config, null, 2) + '\n'], {type: 'application/json'});
  const url = URL.createObjectURL(blob);
  const link = node('a', {href: url, download: 'sparkdeck-deck.json'});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  setStatus('Layout exported', 'saved');
}
async function saveLayout() {
  const errors = validateLayout(config);
  if (errors.length) {
    setStatus(errors[0], 'error');
    return;
  }
  const body = draft();
  saving = true;
  setStatus('Saving…');
  try {
    await json('/api/config', {method: 'PUT', headers: {'Content-Type': 'application/json'}, body});
    saved = body;
    setStatus('Layout saved', 'saved');
  } catch (error) {
    setStatus(`Could not save: ${error.message}`, 'error');
  } finally {
    saving = false;
    if (dirty()) setStatus('Unsaved changes');
    else setStatus('Layout saved', 'saved');
    $('#save').disabled = saving || !dirty() || validateLayout(config).length > 0;
  }
}
function initTheme() {
  let theme = 'light';
  try { theme = localStorage.getItem('sparkdeck-ui-theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'); } catch { /* storage is optional */ }
  document.documentElement.dataset.theme = theme;
  $('#theme-toggle').textContent = theme === 'dark' ? 'Light' : 'Dark';
  $('#theme-toggle').setAttribute('aria-label', `Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`);
}
function wireEvents() {
  initTheme();
  $('#theme-toggle').onclick = () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem('sparkdeck-ui-theme', next); } catch { /* storage is optional */ }
    initTheme();
  };
  $('#save').onclick = saveLayout;
  $('#export-button').onclick = exportLayout;
  $('#add-page').onclick = addPage;
  $('#duplicate-page').onclick = duplicatePage;
  $('#move-up').onclick = () => movePage(selectedPage, selectedPage - 1);
  $('#move-down').onclick = () => movePage(selectedPage, selectedPage + 1);
  $('#remove-page').onclick = removePage;
  $('#restore-panels').onclick = () => { config.pages.push(...clone(missingDefaults())); changed(); renderAll(); };
  $('#reset-button').onclick = () => confirm('Reset the whole layout?', 'This replaces the current draft with the starter pages. Save the layout to apply the reset to your deck.', 'Reset layout', () => {
    config = clone(defaults);
    selectedPage = 0;
    selection = null;
    selectedMetric = null;
    changed();
    renderAll();
  });
  $('#deck-prev').onclick = () => stepDeck(-1);
  $('#deck-next').onclick = () => stepDeck(1);
  $('#page-name').oninput = event => {
    page().name = event.target.value;
    $('#page-title').textContent = page().name || 'Untitled page';
    renderPages();
    changed();
  };
  $('#catalog-search').oninput = event => { catalogQuery = event.target.value; renderCatalog(); };
  document.querySelectorAll('.filter-chip').forEach(chip => chip.onclick = () => {
    catalogGroup = chip.dataset.group;
    document.querySelectorAll('.filter-chip').forEach(other => {
      const active = other === chip;
      other.classList.toggle('is-active', active);
      other.setAttribute('aria-pressed', String(active));
    });
    renderCatalog();
  });
  $('#import-button').onclick = () => { $('#import-error').textContent = ''; $('#import-dialog').showModal(); };
  $('#cancel-import').onclick = () => $('#import-dialog').close();
  $('#import-form').onsubmit = async event => {
    event.preventDefault();
    const file = $('#import-file').files[0];
    if (!file) return;
    try {
      const imported = normalizedLayout(JSON.parse(await file.text()));
      const errors = validateLayout(imported);
      if (errors.length) throw new Error(errors[0]);
      config = imported;
      selectedPage = 0;
      selection = null;
      selectedMetric = null;
      changed();
      renderAll();
      $('#import-dialog').close();
      $('#import-file').value = '';
    } catch (error) { $('#import-error').textContent = `Could not import: ${error.message}`; }
  };
  $('#cancel-confirm').onclick = () => { confirmAction = null; };
  $('#confirm-dialog').addEventListener('close', () => {
    if ($('#confirm-dialog').returnValue === 'confirm' && confirmAction) confirmAction();
    confirmAction = null;
  });
  window.addEventListener('beforeunload', event => {
    if (!dirty()) return;
    event.preventDefault();
    event.returnValue = '';
  });
}

async function init() {
  [config, catalog, panels, defaults] = await Promise.all([
    json('/api/config'), json('/api/catalog'), json('/api/panels'), json('/api/defaults')
  ]);
  config = normalizedLayout(config);
  saved = draft();
  wireEvents();
  $('#editor').hidden = false;
  renderAll();
  setStatus('Layout saved', 'saved');
  startLive();
  setInterval(() => { if (!document.hidden && !drag) refreshDraft(); }, 4000);
}
init().catch(error => {
  $('#status').textContent = `Could not load editor: ${error.message}`;
  $('#status').dataset.state = 'error';
});

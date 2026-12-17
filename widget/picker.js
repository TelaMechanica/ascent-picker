/* Standalone ASCENT Picker widget.
 *
 * Ported from the Ascent Control desktop Picker page (app.js renderPicker and
 * friends), made self-contained: the shared UI helpers are inlined, the pure
 * result-presentation module (picker_status.js) is reused verbatim, and every
 * desktop-nav affordance (open Widget Manager / Widget Layout) is dropped or
 * replaced with a plain note. All fetches go to this widget's loopback server.
 *
 * The config surface works offline. Operations that need a connected receiver
 * (SELECT, APPLY, discovery, runtime) are reported honestly as unavailable when
 * no receiver is wired, rather than inventing device state. */
'use strict';

if(window.parent!==window){
  document.documentElement.dataset.embedded='true';
}

/* ---- inlined shared helpers (mirrors app.js) ---- */
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = v => String(v ?? '').replace(/[&<>"']/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const t = v => v;                       // no i18n catalog in the standalone widget
const translateMarkup = html => html;
const safeErr = v => {
  const x = String(v ?? '').replace(/[A-Za-z]:\\[^:\r\n]+/g, '<local-path>')
                           .replace(/\\\\[^:\r\n]+/g, '<network-path>');
  if (/failed to fetch/i.test(x)) return 'LOCAL WIDGET REQUEST FAILED';
  return x.slice(0, 240);
};
function panel(title, body) {
  return `<div class="panel"><div class="panel-title">${esc(t(title))}</div>`
       + `<div class="panel-body">${translateMarkup(body)}</div></div>`;
}
function notice(text, cls = '') { return `<div class="notice ${cls}">${esc(t(text))}</div>`; }
function noticeHtml(html, cls = '') { return `<div class="notice ${cls}">${html}</div>`; }
const val = (text, cls = '') => ({ __kv: 'styled', text, cls });
function valText(v, cls) {
  if (v && v.__kv === 'styled') return `<span class="${esc(v.cls || '')}">${esc(t(v.text ?? '—'))}</span>`;
  return `<span class="${esc(cls || '')}">${esc(t(v ?? '—'))}</span>`;
}
function kv(k, v, mono = true) {
  const tag = mono ? 'code' : 'span';
  const inner = (v && v.__kv === 'styled')
    ? `<${tag} class="${esc(v.cls)}">${esc(t(v.text ?? '—'))}</${tag}>`
    : `<${tag}>${esc(t(v ?? '—'))}</${tag}>`;
  return `<div class="kv"><span>${esc(t(k))}</span>${inner}</div>`;
}
function kvControl(k, html) {
  return `<div class="kv"><span>${esc(k)}</span><span class="kv-control">${html}</span></div>`;
}

/* ---- widget state ---- */
const state = {
  view: 'picker', advanced: window.parent === window,
  picker: null, pickerLoading: false,
  pickerDiscover: null, pickerDiscoverLoading: false,
  pickerProjection: null, pickerProjectionLoading: false,
  pickerSelecting: false, pickerSaving: false, pickerApplying: false, pickerRuntimePolling: false,
  pickerSelectMsg: null, pickerSelectRequest: null,
};

// No device/connection switching in the standalone widget, so the result context
// (used by the desktop to discard results after the selected device changes) is
// a constant: results always belong to this one widget instance.
function pickerResultContext() { return 'standalone'; }

async function fetchJson(url, allowError = false, timeoutMs = 0) {
  const controller = timeoutMs > 0 && typeof AbortController !== 'undefined' ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    const r = await fetch(url, controller ? { signal: controller.signal } : undefined);
    const j = await r.json();
    if (!r.ok && !allowError) throw new Error((j && (j.message || j.error)) || 'request failed');
    return j;
  } finally { if (timer) clearTimeout(timer); }
}

function pickerOutcomeMessage(j, who) {
  return globalThis.AscentPickerStatus.outcomeMessage(j, who, safeErr);
}

function pickerOperationAvailable(document, id) {
  if (window.parent === window && !Object.hasOwn(document, 'runtime_capabilities')) return true;
  const capabilities = document?.runtime_capabilities;
  const session = capabilities?.receiver_session;
  return capabilities?.schema === 'ascent.widget.runtime-capabilities.v1' &&
    !!session?.receiver_id && !!session.boot_id &&
    capabilities.operations?.[id]?.available === true;
}

async function pollPickerRuntime() {
  const current = state.picker;
  if (!current || document.hidden || state.pickerLoading || state.pickerSaving ||
      state.pickerSelecting || state.pickerRuntimePolling || state.pickerDiscoverLoading ||
      state.pickerProjectionLoading || document.activeElement?.matches?.('#content input, #content select, #content textarea')) return;
  state.pickerRuntimePolling = true;
  let observation;
  try {
    observation = await fetchJson('/api/picker/runtime', true, 5000);
  } catch {
    observation = null;
  } finally {
    state.pickerRuntimePolling = false;
  }
  if (state.picker !== current || state.pickerSelecting || state.pickerSaving) return;
  const capabilities = observation?.runtime_capabilities ?? null;
  const previousSession = current.runtime_capabilities?.receiver_session;
  const session = capabilities?.receiver_session;
  if (previousSession?.boot_id && session?.boot_id) {
    if (previousSession.receiver_id !== session.receiver_id || previousSession.boot_id !== session.boot_id) {
      state.pickerDiscover = null;
      state.pickerProjection = null;
      state.picker = null;
      render();
      return;
    }
    if (session.observed_at_unix_ms < previousSession.observed_at_unix_ms) return;
  }
  const runtime = observation?.runtime || null;
  const fields = {
    runtime,
    runtime_capabilities: capabilities,
    runtime_reason: runtime ? null : observation?.runtime_reason || 'Receiver Picker state did not respond.',
    selected_target: runtime ? observation.selected_target ?? null : null,
    selected_target_nickname: runtime ? observation.selected_target_nickname ?? null : null,
    switch_gate: runtime ? observation.switch_gate : {in_flight: false},
  };
  if (Object.keys(fields).every(key => key === 'runtime_capabilities'
    ? JSON.stringify(capabilities?.operations) === JSON.stringify(current.runtime_capabilities?.operations)
      && JSON.stringify(capabilities?.receiver_profile) === JSON.stringify(current.runtime_capabilities?.receiver_profile)
    : JSON.stringify(fields[key]) === JSON.stringify(current[key]))) {
    current.runtime_capabilities = capabilities;
    return;
  }
  if (document.activeElement?.matches?.('#content input, #content select, #content textarea')) return;
  state.picker = {...current, ...fields};
  render();
}

/* ---- rendering ---- */
function render() { renderPicker(); }

function showContent(html) {
  $('#status').hidden = true;
  const c = $('#content');
  c.hidden = false;
  c.innerHTML = html;
}

function renderPicker() {
  const d = state.picker;
  if (d === null && !state.pickerLoading) {
    state.pickerLoading = true;
    const context = pickerResultContext();
    fetchJson('/api/picker?host=1', true, 6000).then(host => {
      if (context !== pickerResultContext()) return;
      state.picker = host;
      render();
      return fetchJson('/api/picker', true, 30000).then(receiver => {
        if (context !== pickerResultContext()) return;
        state.picker = receiver && receiver.error
          ? { ...host, runtime_reason: receiver.message || receiver.error }
          : receiver;
      }).catch(() => {
        if (context === pickerResultContext())
          state.picker = { ...host, runtime_reason: 'Receiver Picker state did not respond.' };
      });
    }).catch(() => {
      if (context === pickerResultContext())
        state.picker = { error: 'Picker could not read the local configuration.' };
    }).finally(() => {
      state.pickerLoading = false;
      render();
    });
  }
  // Fleet, projection and document all use a single receiver transport.
  // Never fan out their initial reads or replay a selection/configuration.
  if (!state.pickerLoading && state.pickerDiscover == null && !state.pickerDiscoverLoading) {
    state.pickerDiscoverLoading = true;
    const context = pickerResultContext();
    fetchJson('/api/picker/discover', false, 30000)
      .then(j => {
        if (context !== pickerResultContext() || !j.receiver_configured || j.fleet_readable ||
            state.pickerSelecting || state.pickerSaving) return j;
        return fetchJson('/api/picker/discover', false, 30000);
      })
      .then(j => { if (context === pickerResultContext()) state.pickerDiscover = j; })
      .catch(() => { if (context === pickerResultContext()) state.pickerDiscover = { connected: false, reason: 'The backend did not answer.' }; })
      .then(() => { state.pickerDiscoverLoading = false; render(); });
  }
  if (!state.pickerLoading && !state.pickerDiscoverLoading && state.pickerProjection == null && !state.pickerProjectionLoading) {
    state.pickerProjectionLoading = true;
    const context = pickerResultContext();
    fetch('/api/picker/projection').then(r => r.json())
      .then(j => { if (context === pickerResultContext()) state.pickerProjection = j; })
      .catch(() => { if (context === pickerResultContext()) state.pickerProjection = { enabled: false, active_valid_count: 0, cells: [], centers: [], reason: 'The backend did not answer.', receiver: { connected: false } }; })
      .then(() => { state.pickerProjectionLoading = false; render(); });
  }

  paintPicker(d);
}

// A presentation change must never initiate discovery or a receiver read.
function paintPicker(d) {
  const advanced = state.advanced;
  let out = '';
  if (!d) { $('#status').hidden = false; $('#status').textContent = 'Loading Picker…'; $('#content').hidden = true; return; }
  if (d.error) { showContent(notice(d.error, 'error')); return; }

  const cfg = d.config || {}, layout = cfg.layout || {};
  const opts = d.fleet_options || [], cells = d.cells || [];
  const gate = d.switch_gate || {};
  const gateBusy = !!(state.pickerSelecting || gate.in_flight || (d.runtime && d.runtime.busy));
  const proj = state.pickerProjection;
  const projectionKnown = !!(proj && proj.receiver && proj.receiver.connected === true && typeof proj.enabled === 'boolean');
  const pickerDisabled = !d.runtime || !d.runtime.enabled || !!d.runtime.faulted || !projectionKnown || proj.enabled === false;
  const cellCountMismatch = globalThis.AscentPickerStatus.cellCountMismatch(proj, d.runtime);
  const selectBlocked = !pickerOperationAvailable(d, 'picker.select') || gateBusy || pickerDisabled || cellCountMismatch || !!state.pickerSaving;

  const capabilities = globalThis.AscentPickerStatus.pickerCapabilities(d);
  if (advanced && capabilities.label) out += kv('Receiver profile', val(capabilities.label), false);
  const peer = d.runtime?.linked;
  const matched = peer && state.pickerDiscover?.candidates?.filter(c => c.bb_id === peer).length === 1 ? peer : null;
  const discovery = state.pickerDiscover && {...state.pickerDiscover, linked_bb_id: matched, link: matched ? 'LINKED' : null};
  out += pickerDiscoveryPanel(discovery, !!d.runtime);

  const styles = d.icon_styles || [], tokens = d.icon_tokens || [], iconStyle = layout.icon_style || 'vector';
  const discCand = (state.pickerDiscover && state.pickerDiscover.candidates) || [];
  const optBbs = new Set(opts.map(o => o.bb_id));
  const cellOpts = opts.concat(
    discCand.filter(c => !optBbs.has(c.bb_id)).map(c => ({ bb_id: c.bb_id, nickname: c.nickname || c.bb_id })));
  const cellOptBbs = new Set(cellOpts.map(o => o.bb_id));
  let rows = '';
  for (const c of cells) {
    const theseOpts = (c.bb_id && !cellOptBbs.has(c.bb_id))
      ? cellOpts.concat([{ bb_id: c.bb_id, nickname: c.bb_id }]) : cellOpts;
    const sel = `<select class="text-input" data-cell="${c.slot}"><option value="">-</option>`
      + theseOpts.map(o => `<option value="${esc(o.bb_id)}"${o.bb_id === c.bb_id ? ' selected' : ''}>${esc(o.nickname)}</option>`).join('')
      + `</select>`;
    const ic = c.icon || '-';
    const iconSel = `<select class="text-input" data-cell-icon="${c.slot}">`
      + `<option value="-"${(ic === '-' || !ic) ? ' selected' : ''}>(none)</option>`
      + tokens.map(tok => `<option value="${esc(tok)}"${ic === tok ? ' selected' : ''}>${esc(tok.toUpperCase())}</option>`).join('')
      + `</select>`;
    const reportsLive = d.runtime && 'linked' in d.runtime;
    const selBb = reportsLive ? matched : d.selected_target;
    const active = (c.bb_id && selBb && c.bb_id === selBb) ? valText(reportsLive ? 'CONNECTED' : 'SELECTED', 'good') : '';
    const cellName = c.nickname || c.bb_id || '';
    const go = c.bb_id ? `<button class="secondary" data-select-cell="${c.slot}" data-select-name="${esc(cellName)}"${selectBlocked ? ' disabled' : ''}>SELECT</button>` : '';
    rows += `<tr><td>${c.slot + 1}</td><td>${sel}</td>${advanced ? `<td>${iconSel}</td>` : ''}<td>${active}</td><td>${go}</td></tr>`;
  }
  const cellSel = `<select class="text-input" id="pickerCells">`
    + [2, 3, 4, 5, 6, 7, 8].map(n => `<option value="${n}"${(layout.cells || 3) === n ? ' selected' : ''}>${n}</option>`).join('')
    + `</select>`;
  out += panel('VTX RACK',
    kvControl('Configured choices', cellSel)
    + `<p class="muted">Reducing the rack removes choices from the active configuration. Changes save on this computer. Apply them to update the receiver.</p>`
    + `<table><thead><tr><th>#</th><th>VTX (Fleet Management)</th>${advanced ? '<th>GLYPH</th>' : ''}<th></th><th></th></tr></thead>`
    + `<tbody>${rows}</tbody></table>`
    + (advanced ? kvControl('OSD display', `<select class="text-input" id="pickerOsdMode"><option value="rack">Rack</option><option value="single"${layout.single_box ? ' selected' : ''}>Nickname only</option></select>`)
        + kvControl('Glyph only', `<input type="checkbox" role="switch" id="pickerGlyphOnly"${layout.glyph_only ? ' checked' : ''}>`)
        + '<p class="muted">Rack shows all slots. Nickname only shows the connected aircraft in one box. Glyph only replaces the text in either view. A dash means no match or missing glyph.</p>' : '')
    + ((d.hopper_refusals || []).length ? notice('A cell names a VTX this receiver cannot acquire.', 'warn') : ''));

  if (advanced || !d.rc_source?.available) out += pickerRcSourcePanel(d.rc_source);
  if (advanced) out += '<p class="muted">Picker switching uses VRX-local RC/PWM. Host HID does not switch Picker.</p>';
  out += '<p class="muted">The RC table below describes saved configuration on this computer. It takes effect on the receiver only after Apply succeeds.</p>';
  out += pickerActivationPanel(proj);
  if (advanced || cellCountMismatch) out += kv('Receiver active cells', d.runtime ? val(String(d.runtime.active), cellCountMismatch ? 'warnc' : '') : val('unknown', 'muted'), false);
  const bind = cfg.binding || {}, bmode = bind.enabled && bind.mode ? bind.mode : 'off';
  const rcModeSwitch = `<label class="switch-row"><span>Enable RC switching</span>`
    + `<input type="checkbox" role="switch" id="pickerRcMode"${bmode === 'bands' ? ' checked' : ''}><i></i></label>`;
  const rcChannelSelect = `<select class="text-input" id="rcChan" aria-label="Receiver RC channel">`
    + Array.from({ length: 16 }, (_, i) => `<option value="${i + 1}"${(bind.channel || 5) === i + 1 ? ' selected' : ''}>CH${i + 1}</option>`).join('')
    + `</select>`;
  out += panel('RC INPUT (OPTIONAL)',
    `<p class="muted">The receiver reads CRSF or MAVLink RC channels from its local serial mirror. The 1000–2000 µs range is divided `
    + `across active-valid VTX cells with ±10 µs boundary hysteresis. Manual SELECT and RC use the same receiver engine. Apply config to activate saved changes.</p>`
    + rcModeSwitch
    + (bmode === 'bands' && d.runtime && !d.runtime.rc_fresh &&
       d.runtime_capabilities?.receiver_profile?.definition_id === 'vrx.classic'
        ? notice('No fresh RC input. Apply can turn off RC switching and save the rack for desktop use. You can enable RC again when input returns.', 'warn') : '')
    + kvControl('Receiver RC channel', rcChannelSelect)
    + kvControl('Stable hold (ms)', `<input class="text-input" id="pickerHold" type="number" min="0" max="5000" value="${Math.round((bind.hold_stable_s ?? 0.12) * 1000)}">`)
    + kvControl('Advisory cooldown (s)', `<input class="text-input" id="pickerCooldown" type="number" min="0" max="300" step="1" value="${cfg.cooldown_s ?? 0}">`)
    + `<p class="muted">Advisory countdown only; it does not block or delay RC or manual SELECT. Zero hides it.</p>`
    + (bmode === 'carousel' ? notice('Saved button mode requires conversion to Switch mode before applying.', 'warn') : '')
    + `<p class="muted">The receiver parks the VTX being left, verifies stable CONNECT under the target-only candidate list, then restores the joined VTX. An unavailable target recovers once without retrying.</p>`);

  out += `<div class="toolbar"><button class="secondary" id="pickerApplyRuntime"`
    + `${(!pickerOperationAvailable(d, 'picker.config.apply') || state.pickerSaving || gateBusy || d.runtime?.faulted || !projectionKnown || !('config_digest' in d) || d.config_digest_reason) ? ' disabled' : ''}>APPLY CONFIG TO RECEIVER</button></div>`;
  const visibility = pendingVisibility(d);
  if (visibility !== undefined && !state.pickerApplying) out += notice('Apply config to ' + (visibility ? 'show' : 'hide') + ' Picker on this receiver.');
  if (state.pickerApplying) out += '<p role="status">Applying Picker configuration to the receiver…</p>';
  else if (state.pickerSaving) out += '<p role="status">Saving configuration on this computer…</p>';
  if (d.runtime_reason) out += notice(safeErr(d.runtime_reason), 'warn');
  if (d.runtime && d.runtime.faulted) out += notice('Stopped after a failed switch. Diagnose before changing config or restarting the runtime.', 'warn');

  const sdisc = state.pickerDiscover;
  const pPresent = !!d.runtime;
  const selBb = d.selected_target;
  const selLabel = selBb ? (d.selected_target_nickname || ((cellOpts.find(o => o.bb_id === selBb) || {}).nickname) || selBb) : null;
  const linkedBb = matched;
  const linkedLabel = linkedBb ? (((cellOpts.find(o => o.bb_id === linkedBb) || {}).nickname) || linkedBb) : null;
  const gateRow = gate.in_flight ? kv('Switch', val('IN PROGRESS — verifying link', 'warnc'), false) : '';
  const currentSelectMsg = !state.pickerSelecting && (!state.pickerSelectMsg?.receiverContext || state.pickerSelectMsg.receiverContext === pickerResultContext())
    ? globalThis.AscentPickerStatus.currentMessage(state.pickerSelectMsg, d.runtime) : null;
  out += panel('STATUS',
    kvControl('On-unit picker', (sdisc == null) ? valText('CHECKING…', 'muted')
      : pPresent ? valText('RESPONDING', 'good') : valText('STATUS UNAVAILABLE', 'warnc'))
    + (!pPresent && d.runtime_reason ? `<p class="muted">${esc(d.runtime_reason)}</p>` : '')
    + kv('Receiver RC mode', d.runtime ? val(d.runtime.rc_enabled ? 'Switch enabled' : 'Off') : val('unknown', 'muted'), false)
    + (advanced ? kv('Commanded aircraft', (d.runtime && d.runtime.commanded) ? val(d.runtime.commanded) : val('none', 'muted'), false) : '')
    + kv(state.pickerSelecting ? 'Last observed selected aircraft' : 'Selected aircraft', selBb ? val(selLabel) : val(!d.runtime ? 'Selection observation unavailable' : d.runtime.faulted ? 'no verified selection after failed switch' : 'none selected yet', 'muted'), false)
    + kv('Live linked identity', linkedBb ? val(linkedLabel) : val('unavailable', 'muted'), false)
    + gateRow
    + (state.pickerSelecting ? `<p class="muted">Request awaiting reply. Runtime values are earlier observations; this request has no confirmed result yet.</p>` : '')
    + (currentSelectMsg ? notice(currentSelectMsg.text, currentSelectMsg.ok ? '' : 'error') : '')
    + `<p class="muted">"Selected aircraft" is the target verified by the receiver runtime. "Live linked identity" is an advisory receiver read and is often unavailable while following — it never overrides the selection above.</p>`
    + ((sdisc && sdisc.connected && !pPresent) ? `<p class="muted">Selecting needs the on-unit picker on a connected receiver; config saves regardless.</p>` : ''));

  if (advanced) {
    const styleSel = `<select class="text-input" id="pickerIconStyle">`
      + styles.map(s => `<option value="${esc(s.name)}"${s.name === iconStyle ? ' selected' : ''}>${esc(s.label)}</option>`).join('')
      + `</select>`;
    out += panel('GLYPH STYLE',
      `<p class="muted">The icon art used for cell glyphs. Pick a style; assign a glyph per cell above.</p>`
      + kvControl('Style', styleSel));

    const theme = layout.theme || 'dark';
    const tbtn = (v, l) => `<button class="${theme === v ? 'action' : 'secondary'}" data-theme="${v}">${l}</button>`;
    out += panel('BAR PREVIEW',
      `<p class="muted">Read-only cell preview. Placement and size are edited in Ascent Control’s Widget Layout.</p>`
      + pickerBarCanvas(d)
      + kvControl('Show Picker on the receiver', `<input type="checkbox" role="switch" id="pickerVisible"${layout.visible === false ? '' : ' checked'}>`)
      + `<p class="muted">Use APPLY CONFIG TO RECEIVER to update the display. Hiding the bar keeps switching available.</p>`
      + kvControl('Theme', `<div class="segmented">${tbtn('dark', 'DARK')}${tbtn('light', 'LIGHT')}</div>`));
  }
  showContent(out); bindPicker();
  if (state.pickerSaving) $$('#content input, #content select, #content button').forEach(el => { el.disabled = true; });
}

/* RC source identity is receiver-owned; the desktop shows an identity panel here.
 * Standalone it is unavailable, stated plainly. */
function pickerRcSourcePanel(rc) {
  rc = rc || {};
  if (rc.available) return panel('RC SOURCE', kv('RC source', val('Receiver-owned'), false));
  return panel('RC SOURCE',
    `<p class="muted">RC source identity is read from the connected receiver.</p>`
    + notice(safeErr(rc.reason || 'Connect a receiver in Ascent Control to read RC source identity.'), 'warn'));
}

function pickerActivationPanel(proj) {
  if (proj == null) return panel('RC MAPPING & ACTIVATION', '<div class="empty">CHECKING RECEIVER…</div>');
  const rc = proj.receiver || {};
  if (rc.connected !== true || typeof proj.enabled !== 'boolean')
    return panel('RC MAPPING & ACTIVATION',
      kv('Receiver fleet validation', val('UNKNOWN', 'warnc'), false)
      + `<p class="muted">Configured cells are retained. Receiver membership could not be validated; this does not establish that Picker is disabled or that its bar is hidden.</p>`
      + notice(safeErr(rc.reason || proj.reason || proj.error || 'Receiver projection is unavailable. Rescan when the receiver is available.'), 'warn'));
  const n = proj.active_valid_count || 0;
  const head = proj.enabled
    ? kv('Saved configuration', val(n + ' VALID VTX', 'good'), false)
    : kv('Saved configuration', val(proj.reason || 'PICKER DISABLED — NEED AT LEAST 2 VALID VTX', 'warnc'), false);
  let rows = '';
  for (const c of (proj.cells || [])) {
    const name = esc(c.nickname || c.bb_id || '');
    if (c.valid) {
      rows += `<tr><td>${(c.active_index ?? 0) + 1}</td><td>${name} <code>${esc(c.bb_id || '')}</code></td>`
        + `<td>${valText('VALID', 'good')}</td><td><strong>${c.center_us} µs</strong></td>`
        + `<td>${Number.isInteger(c.lower_us) && Number.isInteger(c.upper_us) ? esc(c.lower_us + '–' + c.upper_us + ' µs') : '—'}</td></tr>`;
    } else if (!c.bb_id) {
      rows += '<tr><td>-</td><td>-</td><td>-</td><td>-</td><td>-</td></tr>';
    } else {
      rows += `<tr><td>—</td><td>${name} <code>${esc(c.bb_id || '')}</code></td>`
        + `<td>${valText('UNAVAILABLE', 'warnc')}</td>`
        + `<td class="muted">${esc(c.unavailable_reason || 'NOT IN THIS RECEIVER FLEET')}</td><td>—</td></tr>`;
    }
  }
  const table = (proj.cells || []).length
    ? `<table><thead><tr><th>#</th><th>VTX</th><th>ON THIS RECEIVER</th><th>EdgeTX CENTER (guide)</th><th>RC RANGE (approx.)</th></tr></thead><tbody>${rows}</tbody></table>`
    : `<p class="muted">No VTX configured. Assign aircraft in VTX RACK.</p>`;
  return panel('RC MAPPING & ACTIVATION',
    head
    + `<p class="muted">The 1000–2000 µs RC range is divided evenly across the VALID VTX only. Centers are guides, not exact required values. A 10 µs boundary hysteresis prevents chatter. Invalid VTX get no PWM region and are never switched.</p>`
    + table
    + (proj.enabled ? '' : notice('Picker is DISABLED until at least 2 configured VTX are in this receiver’s fleet. SELECT and headless RC switching are refused and the goggles bar is hidden in this state.', 'warn')));
}

function pickerDiscoveryPanel(disc, runtimeAvailable = false) {
  const rescan = `<button class="secondary" id="pickerRescan">RESCAN</button>`;
  if (disc == null) return panel('CONNECTED VTX', '<div class="empty">CHECKING RECEIVER…</div>');
  if (!disc.connected) {
    const summary = runtimeAvailable ? 'Picker is running. Fleet data is unavailable. Rescan to refresh.'
      : disc.receiver_configured === true ? 'Receiver status unavailable. Rescan to refresh.'
      : disc.receiver_configured === false ? 'Connect a receiver over USB to discover its bound VTXs.'
      : 'Receiver status is unavailable.';
    return panel('CONNECTED VTX',
      `<p class="muted">${summary}</p>`
      + (disc.receiver_configured !== false && disc.reason ? notice(safeErr(disc.reason)) : '')
      + `<div class="toolbar">${rescan}</div>`);
  }
  if (disc.fleet_readable === false)
    return panel('CONNECTED VTX',
      `<p class="muted">The receiver is connected, but its fleet could not be read, so bound VTXs are unavailable.</p>`
      + (disc.reason ? notice(safeErr(disc.reason), 'warn') : '')
      + `<div class="toolbar">${rescan}</div>`);
  const cand = disc.candidates || [];
  const idle = !disc.link || disc.link === 'IDLE' || disc.link === 'NONE';
  const current = disc.linked_bb_id;
  const named = current && cand.find(c => c.bb_id === current)?.nickname;
  const live = current
    ? `<p class="good">${named ? esc(named) + ' · ' : ''}<code>${esc(current)}</code></p>`
    : `<p class="muted">${idle ? 'Live VTX identity unavailable.' : 'Link active. VTX identity unavailable.'}</p>`;
  // Saved candidates remain available in the cell editor. Only a positive
  // live identity belongs here, even when the receiver has a full fleet.
  return panel('CONNECTED VTX', live + `<div class="toolbar">${rescan}</div>`);
}

function pickerBarCanvas(d) {
  const layout = (d.config || {}).layout || {};
  if (layout.visible === false) return '<p class="muted">Saved preview: Picker hidden. RC choices are unchanged. Apply config to update the receiver.</p>';
  const cells = d.cells || [], theme = layout.theme || 'dark';
  const peer = d.runtime?.linked;
  const n = layout.single_box ? 1 : layout.cells || cells.length || 3;
  let inner = '';
  for (let i = 0; i < n; i++) {
    const c = (layout.single_box ? cells.find(item => peer && item.bb_id === peer) : cells[i]) || {};
    const on = c.bb_id && peer && c.bb_id === peer;
    const label = !c.bb_id ? '-' : layout.glyph_only ? (c.icon || '-') : c.nickname || c.bb_id;
    inner += `<div class="canvas-label${on ? ' selected' : ''}">${esc(label)}</div>`;
  }
  return `<div id="pickerCanvas"><div id="pickerBar" class="${theme === 'light' ? 'light' : ''}">${inner}</div></div>`;
}

/* ---- config mutation + actions ---- */
function pickerCfgClone() {
  return JSON.parse(JSON.stringify((state.picker && state.picker.config) || {}));
}
function pickerPost(url, body) {
  return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .then(r => r.json())
    .then(j => {
      if (j && !j.error && j.config) { state.picker = j; state.pickerProjection = null; }
      render(); return j;
    });
}
function pickerSaveCfg(cfg) {
  if (state.pickerSaving) return Promise.resolve(null);
  state.pickerSaving = true;
  if (state.picker) state.picker.config = cfg;
  render();
  return pickerPost('/api/picker/save', cfg).then(j => {
    if (!j || j.error || !j.config) {
      state.pickerSelectMsg = { ok: false, text: 'Host configuration save was not confirmed. Review saved settings before receiver Apply.' };
      state.picker = null;
    }
    return j;
  }).catch(error => {
    state.pickerSelectMsg = { ok: false, text: 'Host configuration save response unavailable. ' + safeErr(error) };
    state.picker = null; return null;
  }).finally(() => { state.pickerSaving = false; render(); });
}

function pickerVisibilityKey(doc) {
  const session = doc?.runtime_capabilities?.receiver_session;
  return session?.receiver_id && session.boot_id && 'config_digest' in doc && !doc.config_digest_reason
    ? JSON.stringify([session.receiver_id, session.boot_id, doc.config_digest]) : null;
}

function pendingVisibility(doc) {
  const edit = state.pickerVisibility;
  return edit?.key && edit.key === pickerVisibilityKey(doc) && edit.visible === doc.config?.layout?.visible
    ? edit.visible : undefined;
}

function bindPicker() {
  const rendered = state.picker;
  const permitted = key => rendered === state.picker
    && globalThis.AscentPickerStatus.pickerCapabilities(rendered)[key];
  $('#pickerApplyRuntime')?.addEventListener('click', async () => {
    if (state.pickerSaving || !permitted('apply') || !pickerOperationAvailable(state.picker, 'picker.config.apply')) return;
    if (rendered.config?.binding?.enabled && rendered.runtime?.rc_fresh === false &&
        rendered.runtime_capabilities?.receiver_profile?.definition_id === 'vrx.classic') {
      if (!confirm('No fresh RC input. Turn off RC switching and apply this rack for desktop switching?')) return;
      const cfg=pickerCfgClone();
      cfg.binding.enabled=false;
      cfg.binding.mode=null;
      const saved=await pickerSaveCfg(cfg);
      if (!saved?.config || saved.config.binding?.enabled !== false || saved !== state.picker ||
          !pickerOperationAvailable(saved, 'picker.config.apply') || saved.config_digest_reason ||
          saved.config_digest !== rendered.config_digest ||
          !saved.runtime_capabilities?.receiver_session?.boot_id ||
          saved.runtime_capabilities.receiver_session.boot_id !== rendered.runtime_capabilities.receiver_session.boot_id ||
          saved.runtime_capabilities.receiver_session.receiver_id !== rendered.runtime_capabilities.receiver_session.receiver_id) {
        state.pickerSelectMsg={ok:false,text:'Receiver config was not sent. Refresh the rack and check RC settings.'};
        render(); return;
      }
    } else if (!confirm('Apply receiver config? RC position changes can release the current video link.')) return;
    state.pickerSaving = true;
    state.pickerApplying = true;
    state.pickerSelectMsg = null;
    render();
    let r;
    try {
      const resp = await fetch('/api/picker/config/apply', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ expected_digest: (state.picker || {}).config_digest || null, target_powered: true,
          visible: pendingVisibility(state.picker) }),
      });
      r = { ok: resp.ok, data: await resp.json() };
      if (r.ok && r.data?.ok) state.pickerVisibility = null;
      state.pickerSelectMsg = {
        ok: !!(r.ok && r.data && r.data.ok),
        text: r.ok && r.data && r.data.ok
          ? 'Receiver config file written. Check receiver active cells and the goggles bar after runtime reload; this response does not verify the display.'
          : (r.data && (r.data.reason || r.data.message || r.data.refusal?.message || r.data.error)) || 'Receiver config result unavailable; inspect before retrying.',
      };
    } catch (error) {
      state.pickerSelectMsg = { ok: false, text: 'Receiver config response unavailable; receiver outcome is unknown. ' + safeErr(error) };
    }
    state.pickerApplying = false;
    state.pickerSaving = false;
    state.picker = null; render();
  });
  $$('select[data-cell]').forEach(el => el.addEventListener('change', () => {
    const cfg = pickerCfgClone(); cfg.hopper = cfg.hopper || { slots: [] };
    const s = cfg.hopper.slots || []; const i = +el.dataset.cell;
    while (s.length <= i) s.push(null); s[i] = el.value || null; cfg.hopper.slots = s;
    pickerSaveCfg(cfg);
  }));
  $('#pickerCells')?.addEventListener('change', e => {
    const cfg = pickerCfgClone(); cfg.layout = cfg.layout || {};
    cfg.layout.cells = +e.target.value; pickerSaveCfg(cfg);
  });
  $$('button[data-theme]').forEach(el => el.addEventListener('click', () => {
    const cfg = pickerCfgClone(); cfg.layout = cfg.layout || {};
    cfg.layout.theme = el.dataset.theme; pickerSaveCfg(cfg);
  }));
  $$('select[data-cell-icon]').forEach(el => el.addEventListener('change', () => {
    const cfg = pickerCfgClone(); const slot = +el.dataset.cellIcon;
    cfg.cell_icons = Array.isArray(cfg.cell_icons) ? cfg.cell_icons : [];
    while (cfg.cell_icons.length <= slot) cfg.cell_icons.push('-');
    cfg.cell_icons[slot] = el.value; pickerSaveCfg(cfg);
  }));
  for (const [id, key] of [['pickerOsdMode','single_box'], ['pickerGlyphOnly','glyph_only']]) {
    $('#'+id)?.addEventListener('change', e => {
      const cfg = pickerCfgClone();
      cfg.layout = {...cfg.layout, [key]: key === 'single_box' ? e.target.value === 'single' : e.target.checked};
      pickerSaveCfg(cfg);
    });
  }
  $('#pickerVisible')?.addEventListener('change', async e => {
    const cfg = pickerCfgClone();
    const visible = e.target.checked;
    const key = pickerVisibilityKey(rendered);
    cfg.layout = { ...cfg.layout, visible };
    state.pickerVisibility = null;
    const saved = await pickerSaveCfg(cfg);
    if (key && key === pickerVisibilityKey(saved) && saved.config?.layout?.visible === visible)
      state.pickerVisibility = {key, visible};
    else if (saved)
      state.pickerSelectMsg = {ok:false, text:'Visibility saved locally. Check the receiver and choose visibility again before applying.'};
    if (saved) render();
  });
  $('#pickerIconStyle')?.addEventListener('change', e => {
    const cfg = pickerCfgClone(); cfg.layout = cfg.layout || {};
    cfg.layout.icon_style = e.target.value; pickerSaveCfg(cfg);
  });
  $('#pickerHold')?.addEventListener('change', e => {
    const cfg = pickerCfgClone(); cfg.binding = cfg.binding || {};
    cfg.binding.hold_stable_s = Math.max(0, Math.min(5000, +e.target.value || 0)) / 1000; pickerSaveCfg(cfg);
  });
  $('#pickerCooldown')?.addEventListener('change', e => {
    const cfg = pickerCfgClone(); cfg.cooldown_s = Math.max(0, Math.min(300, +e.target.value || 0)); pickerSaveCfg(cfg);
  });
  $('#pickerRcMode')?.addEventListener('change', e => {
    const cfg = pickerCfgClone(); cfg.binding = cfg.binding || {};
    const m = e.target.checked ? 'bands' : 'off';
    cfg.binding.mode = (m === 'off') ? null : m; cfg.binding.enabled = m !== 'off';
    if (m === 'bands') {
      const n = (cfg.layout && cfg.layout.cells) || 3, lo = 1000, hi = 2000, step = (hi - lo) / n;
      cfg.binding.bands = []; for (let i = 0; i < n; i++)
        cfg.binding.bands.push({ min: Math.round(lo + i * step), max: Math.round(lo + (i + 1) * step), slot: i });
    }
    pickerSaveCfg(cfg);
  });
  $('#rcChan')?.addEventListener('change', e => {
    const cfg = pickerCfgClone(); cfg.binding = cfg.binding || {};
    cfg.binding.channel = Math.max(1, Math.min(16, +e.target.value || 1)); pickerSaveCfg(cfg);
  });
  $$('button[data-select-cell]').forEach(el => el.addEventListener('click', async () => {
    if (el.disabled || state.pickerSelecting || !permitted('select') || !pickerOperationAvailable(state.picker, 'picker.select')) return;
    const slot = +el.dataset.selectCell;
    const who = el.dataset.selectName || 'the selected VTX';
    if (!confirm('Switch to ' + who + '?\n\nConfirm ' + who + ' is POWERED ON. '
      + 'Switching releases the current video link and can take up to ~60 s to verify by the real link state. It will NOT be retried automatically.')) return;
    el.disabled = true; el.textContent = 'SWITCHING… (receiver verifying link)';
    const context = pickerResultContext(), request = {};
    state.pickerSelectRequest = request;
    state.pickerSelecting = true;
    render();
    let j = null;
    try {
      j = await fetch('/api/picker/select', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ slot, target_powered: true }),
      }).then(async r => { const body = await r.json(); return r.ok ? body : { ...body, ok: false, outcome: 'runtime_unavailable', effects: 'UNKNOWN' }; });
    } catch (_) {}
    if (state.pickerSelectRequest !== request) return;
    state.pickerSelecting = false;
    if (pickerResultContext() !== context) return;
    state.pickerSelectMsg = Object.assign(pickerOutcomeMessage(j, who), { receiverContext: context, operation: j?.operation });
    state.picker = null;
    state.pickerDiscover = null;
    state.pickerProjection = null;
    render();
  }));
  $('#pickerRescan')?.addEventListener('click', () => { state.picker = null; state.pickerDiscover = null; state.pickerProjection = null; render(); });
}

/* ---- view theme + boot ---- */
const viewTheme = $('#view-theme');
viewTheme.addEventListener('change', () => {
  if (viewTheme.value === 'day') document.documentElement.dataset.theme = 'day';
  else delete document.documentElement.dataset.theme;
});

render();

// An embedded view follows the desktop shell's presentation preferences.
{
  const origin = document.referrer.match(/^http:\/\/127[.]0[.]0[.]1:[0-9]{1,5}(?=\/|$)/)?.[0];
  if (window.parent !== window && origin) {
    document.documentElement.dataset.embedded = 'true';
    setInterval(pollPickerRuntime, 2500);
    window.addEventListener('message', event => {
      if (event.source !== window.parent || event.origin !== origin) return;
      const context = event.data;
      if (context?.type !== 'ascent:widget:presentation' ||
          !['day', 'night'].includes(context.theme) || typeof context.advanced !== 'boolean') return;
      const theme = document.querySelector('#view-theme');
      const value = context.theme === 'day' ? 'day' : 'night';
      if (theme && theme.value !== value) {
        theme.value = value;
        theme.dispatchEvent(new Event('change'));
      }
      if (state.advanced !== context.advanced) {
        state.advanced = context.advanced;
        paintPicker(state.picker);
      }
    });
  }
}

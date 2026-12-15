const $ = id => document.getElementById(id);
let data = {companies: [], opportunities: [], providers: [], saved_searches: []};
let sessionToken = '';
let visibleCount = 100;

function safeUrl(value) {
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) ? url.href : null; }
  catch { return null; }
}
function displayCountry(value) {
  if (!value) return '';
  try { return new Intl.DisplayNames(['en'], {type: 'region'}).of(value.toUpperCase()) || value; }
  catch { return value; }
}
function sortItems(items, mode) {
  const dateValue = value => { const parsed = Date.parse(value || ''); return Number.isFinite(parsed) ? parsed : 0; };
  items.sort((a, b) => {
    if (mode === 'posted') return dateValue(b.posted_at) - dateValue(a.posted_at);
    if (mode === 'score') return (Number(b.score) || 0) - (Number(a.score) || 0);
    if (mode === 'title') return String(a.title || a.name || '').localeCompare(String(b.title || b.name || ''));
    return dateValue(b.first_seen) - dateValue(a.first_seen);
  });
  return items;
}
async function getSession() {
  const response = await fetch('/api/session');
  if (!response.ok) throw Error('Could not start local session');
  sessionToken = (await response.json()).token;
}
async function refresh() {
  const response = await fetch('/api/records');
  if (!response.ok) throw Error('Could not load records');
  data = await response.json();
  render();
}
function render() {
  $('demo-banner').hidden = !data.demo_mode;
  $('workspace-badge').textContent = data.demo_mode ? 'Synthetic demo' : 'Local workspace';
  renderProviders();
  renderSavedSearches();
  const type = $('filter').value;
  const verificationFilter = $('verification-filter').value;
  const review = $('review-filter').value;
  const query = $('search').value.trim().toLocaleLowerCase();
  const locationQuery = $('location-filter').value.trim().toLocaleLowerCase();
  const locationAliases = {munich: ['munich', 'münchen', 'muenchen'], 'münchen': ['munich', 'münchen', 'muenchen'], germany: ['germany', 'deutschland'], deutschland: ['germany', 'deutschland']};
  const locationTerms = Object.prototype.hasOwnProperty.call(locationAliases, locationQuery) ? locationAliases[locationQuery] : [locationQuery];
  const active = item => item.screening_state !== 'excluded' && !['submitted','blocked','dismissed'].includes(item.review_state);
  $('company-count').textContent = data.companies.filter(item => item.screening_state !== 'excluded').length;
  $('opportunity-count').textContent = data.opportunities.filter(active).length;
  const attempts = data.providers.map(item => Date.parse(item.last_attempt || '')).filter(Number.isFinite);
  $('last-scan').textContent = attempts.length ? new Date(Math.max(...attempts)).toLocaleString() : '—';
  const companies = data.companies.map(item => ({...item, kind: 'company'}));
  const items = sortItems([...companies, ...data.opportunities].filter(item => {
    if (type === 'opportunities' && item.kind === 'company') return false;
    if (type !== 'all' && type !== 'opportunities' && (item.kind || item.opportunity_type) !== type) return false;
    if (verificationFilter !== 'all' && (item.kind === 'company' || item.verification_state !== verificationFilter)) return false;
    if (item.kind !== 'company') {
      if (review === 'active' && !active(item)) return false;
      if (review !== 'all' && review !== 'active' && item.review_state !== review) return false;
    } else if (review !== 'active' && review !== 'all') return false;
    else if (review === 'active' && item.screening_state === 'excluded') return false;
    const location = [item.location, item.address, displayCountry(item.country)].filter(Boolean).join(' ').toLocaleLowerCase();
    if (locationQuery && !locationTerms.some(term => location.includes(term))) return false;
    const haystack = [item.title, item.name, item.company, item.location, item.address, item.description].filter(Boolean).join(' ').toLocaleLowerCase();
    return haystack.includes(query);
  }), $('sort').value);
  const list = $('records');
  list.replaceChildren();
  if (!items.length) {
    const empty = document.createElement('p');
    empty.className = 'empty';
    empty.textContent = query || locationQuery ? 'No matching records. Try a broader search or clear the filters.'
      : verificationFilter === 'verified' ? 'No leads have a current source check with open, eligible and free application facts.'
      : verificationFilter === 'unverified' ? 'No leads need a source check under these filters.'
      : review === 'active' && (data.opportunities.length || data.companies.length)
        ? 'No active leads match. Inspect filtered listings and their reasons in All states.'
        : 'No records yet. Run a jobs or freelance scan to populate your feed.';
    list.append(empty);
    if (review === 'active' && !query && (data.opportunities.length || data.companies.length)) {
      const showAll = document.createElement('button'); showAll.type = 'button';
      showAll.textContent = 'Show all states';
      showAll.addEventListener('click', () => { $('review-filter').value = 'all'; render(); });
      list.append(showAll);
    }
    return;
  }
  for (const item of items.slice(0, visibleCount)) {
    const row = document.createElement('article'); row.className = 'record';
    const top = document.createElement('div'); top.className = 'record-top';
    const tag = document.createElement('span'); tag.className = 'tag'; tag.textContent = item.kind || item.opportunity_type;
    const title = document.createElement('h3'); title.textContent = item.title || item.name || 'Untitled';
    top.append(tag, title); row.append(top);
    const osmCountryUnverified = item.kind === 'company' &&
      ['openstreetmap_overpass', 'openstreetmap_extract'].includes(item.source) &&
      !item.metadata?.country_evidence && !item.metadata?.['addr:country'];
    const countryLabel = item.kind === 'company' && (!item.country || osmCountryUnverified)
      ? 'Country unverified' : displayCountry(item.country);
    const meta = document.createElement('p');
    meta.textContent = [item.company, item.category, item.location, item.address, countryLabel, item.source].filter(Boolean).join(' · ');
    row.append(meta);
    const screening = item.metadata && item.metadata.screening;
    const checkedEligibility = item.verification?.work_eligibility;
    const checkedCost = item.verification?.application_cost;
    const effectiveEligibility = checkedEligibility && checkedEligibility !== 'unverified'
      ? checkedEligibility : item.remote_eligibility || screening?.work_eligibility || 'Unverified';
    const effectiveCost = checkedCost && checkedCost !== 'unverified'
      ? checkedCost : item.application_cost || screening?.application_cost || 'Unverified';
    if (item.kind !== 'company') {
      if (item.seen_in_latest_scan === false) {
        const missing = document.createElement('p'); missing.className = 'freshness-warning';
        missing.textContent = 'Not returned in this source’s latest successful batch. This does not prove the listing closed; check the original source before applying.';
        row.append(missing);
      }
      const lastSeen = Date.parse(item.last_seen || '');
      const daysSinceSeen = Number.isFinite(lastSeen) ? Math.floor((Date.now() - lastSeen) / 86400000) : null;
      if (daysSinceSeen === null || daysSinceSeen >= 14) {
        const freshness = document.createElement('p'); freshness.className = 'freshness-warning';
        freshness.textContent = daysSinceSeen === null
          ? 'Source freshness unknown. Verify this listing is still open before applying.'
          : `Last confirmed ${daysSinceSeen} days ago. Verify this listing is still open before applying.`;
        row.append(freshness);
      }
      const facts = [['Posted', item.posted_at], ['Deadline', item.deadline], ['Work type', item.work_type],
        ['Seniority', item.seniority], ['Remote', effectiveEligibility], ['Language', item.language],
        ['Rate', item.rate], ['Apply cost', effectiveCost]]
        .filter(([, value]) => value).map(([label, value]) => `${label}: ${value}`);
      if (facts.length) { const details = document.createElement('p'); details.className = 'record-facts'; details.textContent = facts.join(' · '); row.append(details); }
    }
    if (item.screening_state) {
      const decision = document.createElement('p'); decision.className = 'screening';
      decision.textContent = item.screening_state === 'excluded' ? `Filtered: ${item.screening_reason}`
        : data.demo_mode ? 'Synthetic example for trying the review controls. No application is possible.'
        : item.verification_state === 'verified' ? `Verified by you on ${new Date(item.verification.verified_at).toLocaleDateString()}. Recheck within seven days or if the source changes.`
        : item.screening_state === 'needs_review' ? 'Next: check work location, eligibility and application cost on the source listing before applying.'
        : 'Screening checks passed';
      row.append(decision);
    }
    if (screening) {
      const note = document.createElement('p'); note.className = 'screening';
      note.textContent = `Eligibility: ${effectiveEligibility} · Application cost: ${effectiveCost}`;
      row.append(note);
    }
    const link = safeUrl(item.source_evidence_url || item.canonical_url || item.website || item.metadata?.osm_url);
    if (link) {
      const anchor = document.createElement('a'); anchor.href = link; anchor.target = '_blank'; anchor.rel = 'noopener noreferrer'; anchor.textContent = 'View source ↗'; row.append(anchor);
    }
    const detail = document.createElement('details'); detail.className = 'record-detail';
    const summary = document.createElement('summary'); summary.textContent = 'Review details'; detail.append(summary);
    const detailBody = document.createElement('div'); detailBody.className = 'detail-body';
    const addFact = (label, value) => {
      if (value === undefined || value === null || value === '') return;
      const fact = document.createElement('p'); const strong = document.createElement('strong'); strong.textContent = `${label}: `;
      fact.append(strong, document.createTextNode(String(value))); detailBody.append(fact);
    };
    addFact('Source', item.source);
    addFact('Data attribution', item.metadata?.attribution);
    addFact('Data license', item.metadata?.license);
    addFact('Source extract updated', item.metadata?.source_file_modified);
    addFact('First found', item.first_seen);
    addFact('Last seen', item.last_seen);
    addFact('Posted', item.posted_at);
    addFact('Deadline', item.deadline);
    addFact('Country', countryLabel);
    addFact('Search center country', displayCountry(item.metadata?.search_center_country));
    addFact('Eligibility', effectiveEligibility);
    addFact('Application cost', effectiveCost);
    if (item.fit_term_count) {
      addFact('Keyword fit', `${item.fit_terms.length} of ${item.fit_term_count} configured ranking terms`);
      addFact('Matched ranking terms', item.fit_terms.join(', ') || 'None');
    }
    addFact('Source checked', item.verification?.verified_at);
    addFact('Checked eligibility', item.verification?.work_eligibility);
    addFact('Checked application cost', item.verification?.application_cost);
    if (item.screening_reason) addFact('Screening reason', item.screening_reason);
    if (item.verification_stale) addFact('Source check', item.verification_stale_reason === 'check_expired'
      ? 'Expired after seven days. Check the listing again.' : 'Expired because the source listing changed. Check it again.');
    if (item.description && !['none', 'nan', 'null'].includes(String(item.description).trim().toLowerCase()))
      addFact('Source description', String(item.description).slice(0, 6000));
    if (link) { const evidence = document.createElement('a'); evidence.href = link; evidence.target = '_blank';
      evidence.rel = 'noopener noreferrer'; evidence.textContent = 'Open source listing ↗'; detailBody.append(evidence); }
    if (item.kind !== 'company' && link?.startsWith('https://') && !data.demo_mode) {
      const verification = document.createElement('div'); verification.className = 'verification-controls';
      const heading = document.createElement('strong'); heading.textContent = 'Record your source check'; verification.append(heading);
      const choose = (labelText, values, current) => {
        const label = document.createElement('label'); label.textContent = labelText;
        const select = document.createElement('select');
        for (const [value, caption] of values) { const option = document.createElement('option'); option.value = value; option.textContent = caption; select.append(option); }
        select.value = current; label.append(select); verification.append(label); return select;
      };
      const eligibility = choose('Work from Germany', [['unverified', 'Unverified'], ['eligible_from_germany', 'Allowed'], ['ineligible_from_germany', 'Not allowed']], item.verification?.work_eligibility || 'unverified');
      const cost = choose('Application cost', [['unverified', 'Unverified'], ['free', 'Free'], ['paid', 'Paid'], ['credits', 'Credits required'], ['subscription', 'Subscription required']], item.verification?.application_cost || 'unverified');
      const openLabel = document.createElement('label'); openLabel.className = 'verification-checkbox';
      const open = document.createElement('input'); open.type = 'checkbox'; open.checked = item.verification?.posting_open !== 0;
      openLabel.append(open, document.createTextNode('Source listing is still open')); verification.append(openLabel);
      const save = document.createElement('button'); save.type = 'button'; save.textContent = 'Save source check';
      save.addEventListener('click', async () => {
        try {
          const response = await fetch('/api/verify', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Radar-Token': sessionToken},
            body: JSON.stringify({id: item.id, work_eligibility: eligibility.value, application_cost: cost.value, posting_open: open.checked})});
          const result = await response.json(); if (!response.ok) throw Error(result.error || 'Could not save source check');
          await refresh(); $('status').textContent = 'Source check saved. Positive checks expire after seven days or if the listing changes.';
        } catch (error) { $('status').textContent = error.message; }
      });
      verification.append(save);
      if (item.verification || item.verification_stale) {
        const clear = document.createElement('button'); clear.type = 'button'; clear.textContent = 'Clear source check';
        clear.addEventListener('click', async () => {
          try {
            const response = await fetch('/api/verify', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Radar-Token': sessionToken},
              body: JSON.stringify({id: item.id, clear: true})});
            const result = await response.json(); if (!response.ok) throw Error(result.error || 'Could not clear source check');
            await refresh(); $('status').textContent = 'Source check cleared.';
          } catch (error) { $('status').textContent = error.message; }
        });
        verification.append(clear);
      }
      detailBody.append(verification);
    }
    if (item.kind !== 'company') {
      const notes = document.createElement('div'); notes.className = 'review-notes';
      const label = document.createElement('label'); label.textContent = 'Your review notes and next action';
      const input = document.createElement('textarea'); input.rows = 3; input.maxLength = 4000; input.value = item.review_note || ''; label.append(input); notes.append(label);
      const save = document.createElement('button'); save.type='button'; save.textContent='Save notes'; notes.append(save);
      save.addEventListener('click', async () => {
        save.disabled = true;
        try {
          const response = await fetch('/api/review-note', {method:'POST',headers:{'Content-Type':'application/json','X-Radar-Token':sessionToken},body:JSON.stringify({id:item.id,note:input.value})});
          const result=await response.json(); if (!response.ok) throw Error(result.error || 'Could not save notes');
          item.review_note=input.value.trim(); $('status').textContent='Review notes saved.';
        } catch(error) { $('status').textContent=error.message; } finally { save.disabled=false; }
      });
      detailBody.append(notes);
    }
    detail.append(detailBody); row.append(detail);
    if (item.kind !== 'company') {
      const actions = document.createElement('div'); actions.className = 'review-actions';
      const label = document.createElement('label'); label.textContent = 'Review status';
      const select = document.createElement('select'); select.setAttribute('aria-label', `Review status for ${item.title || 'opportunity'}`);
      for (const value of ['new', 'saved', 'proposed', 'submitted', 'blocked', 'dismissed']) {
        const option = document.createElement('option'); option.value = value; option.textContent = value[0].toUpperCase() + value.slice(1); select.append(option);
      }
      select.value = item.review_state;
      select.addEventListener('change', async () => { const previous = item.review_state; if (!await setReview(item.id, select.value)) select.value = previous; });
      label.append(select); actions.append(label);
      row.append(actions);
    }
    list.append(row);
  }
  if (items.length > visibleCount) {
    const more = document.createElement('button'); more.type = 'button'; more.className = 'load-more';
    more.textContent = `Show 100 more · ${visibleCount} of ${items.length} shown`;
    more.addEventListener('click', () => { visibleCount += 100; render(); });
    list.append(more);
  }
}
function renderSavedSearches() {
  const select = $('saved-search'); const selected = select.value;
  select.replaceChildren();
  const empty = document.createElement('option'); empty.value = ''; empty.textContent = 'Choose a saved search'; select.append(empty);
  for (const search of data.saved_searches || []) {
    const option = document.createElement('option'); option.value = String(search.id); option.textContent = search.name; select.append(option);
  }
  if ([...select.options].some(option => option.value === selected)) select.value = selected;
}
function scanSettings() {
  const latitude = $('latitude').value.trim(); const longitude = $('longitude').value.trim();
  if (Boolean(latitude) !== Boolean(longitude)) throw Error('Enter both latitude and longitude');
  const settings = {command: $('command').value, location: $('location').value,
    radius_km: Number($('radius').value), country: $('country').value};
  if (latitude) { settings.latitude = Number(latitude); settings.longitude = Number(longitude); }
  return settings;
}
async function updateSearch(action, extra) {
  const response = await fetch('/api/searches', {method: 'POST', headers: {'Content-Type': 'application/json',
    'X-Radar-Token': sessionToken}, body: JSON.stringify({action, ...extra})});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Could not update saved search');
  data.saved_searches = result.saved_searches;
  renderSavedSearches();
  return result;
}
$('save-search').addEventListener('click', async () => {
  try {
    const name = $('search-name').value.trim();
    const result = await updateSearch('save', {name, settings: scanSettings()});
    $('saved-search').value = String(result.id);
    $('status').textContent = `Saved search “${name}”.`;
  } catch (error) { $('status').textContent = error.message; }
});
$('load-search').addEventListener('click', () => {
  const selected = data.saved_searches.find(search => String(search.id) === $('saved-search').value);
  if (!selected) { $('status').textContent = 'Choose a saved search first.'; return; }
  const settings = selected.settings;
  for (const id of ['command', 'location', 'country']) $(id).value = settings[id];
  $('radius').value = settings.radius_km;
  $('latitude').value = settings.latitude ?? ''; $('longitude').value = settings.longitude ?? '';
  $('search-name').value = selected.name;
  $('status').textContent = `Loaded “${selected.name}”. Run scan when ready.`;
});
$('delete-search').addEventListener('click', async () => {
  const id = Number($('saved-search').value);
  if (!id) { $('status').textContent = 'Choose a saved search first.'; return; }
  try { await updateSearch('delete', {id}); $('status').textContent = 'Saved search removed.'; }
  catch (error) { $('status').textContent = error.message; }
});
function renderProviders() {
  const list = $('providers'); list.replaceChildren();
  if (!data.providers || !data.providers.length) {
    const empty = document.createElement('p'); empty.className = 'empty'; empty.textContent = 'Run a scan to see source status.'; list.append(empty); return;
  }
  for (const source of data.providers) {
    const row = document.createElement('div'); row.className = 'provider-row';
    const name = document.createElement('strong'); name.textContent = `${source.channel} · ${source.source}`;
    const state = document.createElement('span'); state.className = `provider-state state-${source.status}`;
    state.textContent = source.status.replace('_', ' ');
    const count = document.createElement('span'); count.textContent = `${source.result_count} returned`;
    const time = document.createElement('span');
    time.textContent = `Last checked: ${new Date(source.last_attempt).toLocaleString()} · ` +
      (source.last_success ? `Last success: ${new Date(source.last_success).toLocaleString()}` : 'No successful run');
    row.append(name, state, count, time);
    if (source.error) { const error = document.createElement('span'); error.textContent = source.error; row.append(error); }
    list.append(row);
  }
}
async function setReview(id, state) {
  try {
    const response = await fetch('/api/review', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Radar-Token': sessionToken}, body: JSON.stringify({id, state})});
    const result = await response.json();
    if (!response.ok) throw Error(result.error || 'Could not update review state');
    const item = data.opportunities.find(row => row.id === id);
    if (item) item.review_state = state;
    render();
    $('status').textContent = `Opportunity marked ${state}.`;
    return true;
  } catch (error) { $('status').textContent = error.message; return false; }
}
$('download-shortlist').addEventListener('click', async () => {
  try {
    const response = await fetch('/api/shortlist.csv', {headers: {'X-Radar-Token': sessionToken}});
    if (!response.ok) throw Error('Could not download shortlist');
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement('a'); link.href = url; link.download = 'opportunity-shortlist.csv';
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    $('status').textContent = 'Shortlist downloaded. It includes saved and proposed leads that pass the current filters.';
  } catch (error) { $('status').textContent = error.message; }
});
for (const id of ['filter', 'verification-filter', 'review-filter', 'sort', 'search', 'location-filter']) $(id).addEventListener(id === 'search' || id === 'location-filter' ? 'input' : 'change', () => { visibleCount = 100; render(); });
$('scan').addEventListener('click', async () => {
  const button = $('scan'); button.disabled = true;
  $('status').textContent = 'Scanning sources… this can take several minutes.';
  try {
    const request = scanSettings();
    const response = await fetch('/api/scan', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Radar-Token': sessionToken}, body: JSON.stringify(request)});
    const result = await response.json();
    if (!response.ok) throw Error(result.error || 'Scan failed');
    await refresh();
    const center = result.center || result.companies?.center;
    const scans = request.command === 'all' ? [result.companies, result.jobs, result.freelance] : [result];
    const added = scans.reduce((n, scan) => n + (scan?.counts?.new || 0), 0);
    const filtered = scans.reduce((n, scan) => n + (scan?.counts?.filtered || 0), 0);
    const errors = scans.flatMap(scan => scan?.provider_errors || []);
    const reasons = scans.flatMap(scan => Object.entries(scan?.filter_reasons || {}).map(([reason, count]) => `${count} ${reason.toLowerCase()}`));
    $('status').textContent = `Scan complete${center ? ` around ${center.label}` : ''}. ${added} new leads; ${filtered} filtered.${reasons.length ? ` Reasons: ${reasons.join(', ')}.` : ''}${errors.length ? ` Source errors: ${errors.join('; ')}.` : ''}`;
  } catch (error) { $('status').textContent = 'Scan error: ' + error.message; }
  finally { button.disabled = false; }
});
getSession().then(refresh).catch(error => { $('status').textContent = error.message; });
const profileFields = ['include_keywords','include_job_title_keywords','excluded_title_keywords','excluded_seniorities','exclude_keywords','include_tender_title_keywords','excluded_tender_title_keywords'];
let profileLoaded = false;
$('profile-panel').addEventListener('toggle', async () => {
  if (!$('profile-panel').open || profileLoaded) return;
  try {
    const response = await fetch('/api/profile', {headers:{'X-Radar-Token':sessionToken}}); const result = await response.json();
    if (!response.ok) throw Error(result.error || 'Could not load profile');
    const form = $('search-profile'); for (const name of profileFields) form.elements[name].value = result.settings[name].join('\n');
    form.elements.max_age_days.value = result.settings.max_age_days ?? '';
    for (const name of ['free_application_only','require_germany_eligibility']) form.elements[name].checked = result.settings[name];
    form.querySelector('button').disabled = !result.editable; profileLoaded = true;
  } catch(error) { $('status').textContent=error.message; }
});
$('search-profile').addEventListener('submit', async event => {
  event.preventDefault(); const form=event.currentTarget; const button=form.querySelector('button'); button.disabled=true;
  try {
    const settings = {}; for (const name of profileFields) settings[name]=form.elements[name].value.split('\n').map(v=>v.trim()).filter(Boolean);
    settings.max_age_days=form.elements.max_age_days.value ? Number(form.elements.max_age_days.value) : null;
    for (const name of ['free_application_only','require_germany_eligibility']) settings[name]=form.elements[name].checked;
    const response=await fetch('/api/profile',{method:'POST',headers:{'Content-Type':'application/json','X-Radar-Token':sessionToken},body:JSON.stringify(settings)}); const result=await response.json();
    if (!response.ok) throw Error(result.error || 'Could not save profile'); await refresh(); $('status').textContent='Search profile saved. Your existing queue has been screened again.';
  } catch(error) { $('status').textContent=error.message; } finally { button.disabled=false; }
});
$('manual-lead').addEventListener('submit', async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button'); button.disabled = true;
  try {
    const response = await fetch('/api/manual-lead', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Radar-Token': sessionToken}, body: JSON.stringify(Object.fromEntries(new FormData(form)))});
    const result = await response.json();
    if (!response.ok) throw Error(result.error || 'Could not save lead');
    form.reset(); $('filter').value = 'opportunities'; $('review-filter').value = result.already_exists ? 'all' : 'saved'; $('verification-filter').value = 'all'; $('search').value = ''; $('location-filter').value = '';
    await refresh();
    $('status').textContent = result.already_exists ? 'This link is already in your records. Existing review history was retained.' : `Lead saved.${Object.keys(result.filter_reasons).length ? ' Needs review: ' + Object.keys(result.filter_reasons).join(', ') + '.' : ''}`;
  } catch (error) { $('status').textContent = error.message; }
  finally { button.disabled = false; }
});
$('project-alert').addEventListener('submit', async event => {
  event.preventDefault(); const form = event.currentTarget; const button = form.querySelector('button'); button.disabled = true;
  try {
    const response = await fetch('/api/project-alert', {method:'POST', headers:{'Content-Type':'application/json','X-Radar-Token':sessionToken}, body:JSON.stringify(Object.fromEntries(new FormData(form)))});
    const result = await response.json(); if (!response.ok) throw Error(result.error || 'Could not import projects');
    form.reset(); $('filter').value='freelance'; $('review-filter').value='saved'; $('verification-filter').value='all'; $('search').value=''; $('location-filter').value='';
    await refresh(); $('status').textContent=`Imported ${result.saved} projects; ${result.duplicates} already saved. Check the listing for availability and costs.`;
  } catch(error) { $('status').textContent=error.message; } finally { button.disabled=false; }
});

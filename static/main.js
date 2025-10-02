let popChart, yoyChart, gdpTotalChart, gdpPcChart, scoreBreakdownChart, cmpChart, nbChart, nearbyChart;
let nbMap, nbMarkersLayer;
let cityMap, cityMarkersLayer;

function fmtPct(x) {
  if (x === null || x === undefined || x === "") return "-";
  const v = Number(x);
  if (Number.isNaN(v)) return "-";
  return (v * 100).toFixed(2) + "%";
}

async function fetchNearby(name, uf, radiusKm = 40, limit = 10) {
  const params = new URLSearchParams();
  if (name) params.set('name', name);
  if (uf) params.set('uf', uf);
  params.set('radius_km', String(radiusKm));
  params.set('limit', String(limit));
  const resp = await fetch(`/api/city/nearby?${params.toString()}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || 'Erro ao buscar cidades vizinhas');
  }
  return resp.json();
}

async function fetchNeighborhoodScores(name, uf) {
  const params = new URLSearchParams();
  if (name) params.set('name', name);
  if (uf) params.set('uf', uf);
  const resp = await fetch(`/api/neighborhoods/score?${params.toString()}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || 'Erro ao buscar bairros');
  }
  return resp.json();
}

async function fetchCompare(cities, years) {
  const params = new URLSearchParams();
  if (cities) params.set('cities', cities);
  if (years) params.set('years', years);
  const resp = await fetch(`/api/cities/compare?${params.toString()}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || 'Erro na comparação');
  }
  return resp.json();
}

async function fetchScore(name, uf, years) {
  const params = new URLSearchParams();
  if (name) params.set('name', name);
  if (uf) params.set('uf', uf);
  if (years) params.set('years', years);
  const resp = await fetch(`/api/city/score?${params.toString()}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || 'Erro na requisição de score');
  }
  return resp.json();
}

async function fetchGdp(name, uf, years) {
  const params = new URLSearchParams();
  if (name) params.set('name', name);
  if (uf) params.set('uf', uf);
  // Não enviar 'years' para o endpoint de PIB; backend usará 'all'
  const resp = await fetch(`/api/city/gdp?${params.toString()}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || 'Erro na requisição GDP');
  }
  return resp.json();
}

function fmtInt(x) {
  if (x === null || x === undefined || x === "") return "-";
  return Number(x).toLocaleString('pt-BR');
}

async function fetchCity(name, uf, years) {
  const params = new URLSearchParams();
  if (name) params.set('name', name);
  if (uf) params.set('uf', uf);
  if (years) params.set('years', years);
  const resp = await fetch(`/api/city?${params.toString()}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || 'Erro na requisição');
  }
  return resp.json();
}

// Insights endpoint (heurístico) – usado em onSearch()
async function fetchInsights(name, uf, years) {
  const params = new URLSearchParams();
  if (name) params.set('name', name);
  if (uf) params.set('uf', uf);
  if (years) params.set('years', years);
  const resp = await fetch(`/api/insights?${params.toString()}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || 'Erro ao buscar insights');
  }
  return resp.json();
}

// --- City map helpers (Leaflet) ---
async function fetchCityNeighborhoods(name, uf) {
  const params = new URLSearchParams();
  if (name) params.set('name', name);
  if (uf) params.set('uf', uf);
  const resp = await fetch(`/api/city/neighborhoods?${params.toString()}`);
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ error: resp.statusText }));
    throw new Error(err.error || 'Erro ao buscar bairros da cidade');
  }
  return resp.json();
}

async function geocodeCityFallback(name, uf) {
  try {
    const params = new URLSearchParams();
    if (name) params.set('name', name);
    if (uf) params.set('uf', uf);
    const resp = await fetch(`/api/geocode?${params.toString()}`);
    if (!resp.ok) return null;
    const data = await resp.json().catch(() => null);
    if (!data || (typeof data.lat !== 'number' && typeof data.lon !== 'number')) return null;
    const bbox = Array.isArray(data.bbox) && data.bbox.length === 4 ? [Number(data.bbox[0]), Number(data.bbox[1]), Number(data.bbox[2]), Number(data.bbox[3])] : null;
    return { lat: typeof data.lat === 'number' ? data.lat : NaN, lon: typeof data.lon === 'number' ? data.lon : NaN, bbox };
  } catch (_) {
    return null;
  }
}

function ensureCityMap() {
  if (!cityMap) {
    const el = document.getElementById('city-map');
    if (!el) return null;
    cityMap = L.map('city-map');
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap contributors'
    }).addTo(cityMap);
    cityMarkersLayer = L.layerGroup().addTo(cityMap);
    // Pane dedicado para labels de vizinhas, acima dos marcadores padrão
    if (!cityMap.getPane('nearbyLabels')) {
      cityMap.createPane('nearbyLabels');
      const p = cityMap.getPane('nearbyLabels');
      if (p) p.style.zIndex = 650;
    }
  }
  return cityMap;
}

async function renderCityMap(name, uf) {
  const map = ensureCityMap();
  if (!map) return;
  if (cityMarkersLayer) cityMarkersLayer.clearLayers();
  try {
    const nb = await fetchCityNeighborhoods(name, uf);
    const items = nb.items || [];
    const bounds = [];
    for (const it of items) {
      if (typeof it.lat === 'number' && typeof it.lon === 'number') {
        const m = L.marker([it.lat, it.lon]).bindPopup(`<strong>${(it.name||'-')}</strong>`);
        cityMarkersLayer.addLayer(m);
        bounds.push([it.lat, it.lon]);
      }
    }
    if (bounds.length) {
      map.fitBounds(bounds, { padding: [20, 20] });
      return;
    }
    // Fallback geocode (quando não houver bairros)
    const gc = await geocodeCityFallback(name, uf);
    if (gc) {
      if (gc.bbox && Array.isArray(gc.bbox)) {
        const sw = [gc.bbox[0], gc.bbox[2]];
        const ne = [gc.bbox[1], gc.bbox[3]];
        map.fitBounds([sw, ne], { padding: [20, 20] });
      } else if (!Number.isNaN(gc.lat) && !Number.isNaN(gc.lon)) {
        map.setView([gc.lat, gc.lon], 11);
      }
    }
  } catch (_) {
    // silencioso: mantém mapa sem alterar
  }
}

function renderCharts(series) {
  const labels = series.map(r => r.year);
  const values = series.map(r => r.value);
  const yoy = series.map(r => (r.yoy_growth === null || r.yoy_growth === undefined || r.yoy_growth === "") ? null : Number(r.yoy_growth));

  const popCtx = document.getElementById('popChart');
  const yoyCtx = document.getElementById('yoyChart');

  if (popChart) popChart.destroy();
  if (yoyChart) yoyChart.destroy();
  if (gdpTotalChart) gdpTotalChart.destroy();
  if (gdpPcChart) gdpPcChart.destroy();
  if (scoreBreakdownChart) scoreBreakdownChart.destroy();

  popChart = new Chart(popCtx, {
    type: 'line',
    data: {
      labels,
      datasets: [{
        label: 'População',
        data: values,
        borderColor: '#2563eb',
        backgroundColor: 'rgba(37, 99, 235, 0.1)',
        tension: 0.2,
      }]
    },
    options: {
      responsive: true,
      scales: {
        y: { ticks: { callback: v => v.toLocaleString('pt-BR') } }
      }
    }
  });

  yoyChart = new Chart(yoyCtx, {
    type: 'bar',
    data: {
      labels,
      datasets: [{
        label: 'Crescimento YoY',
        data: yoy,
        backgroundColor: '#16a34a'
      }]
    },
    options: {
      responsive: true,
      scales: {
        y: { ticks: { callback: v => (v * 100).toFixed(1) + '%' } }
      }
    }
  });
}

async function onSearch() {
  const name = document.getElementById('city-input').value.trim();
  const uf = document.getElementById('uf-input').value.trim();
  const years = document.getElementById('years-input').value.trim();
  const result = document.getElementById('result');
  const errorBox = document.getElementById('error');

  errorBox.classList.add('hidden');
  errorBox.textContent = '';

  try {
    const [data, gdp, score, insights] = await Promise.all([
      fetchCity(name, uf, years),
      fetchGdp(name, uf, years),
      fetchScore(name, uf, years),
      fetchInsights(name, uf, years),
    ]);
    document.getElementById('ibge-code').textContent = data.ibge_code;
    if (data.summary) {
      document.getElementById('last-year').textContent = data.summary.last_year ?? '-';
      document.getElementById('last-pop').textContent = fmtInt(data.summary.last_population);
      document.getElementById('last-yoy').textContent = fmtPct(data.summary.last_yoy_growth);
      document.getElementById('cagr-5y').textContent = fmtPct(data.summary.cagr_5y);
    }
    renderCharts(data.series);
    // GDP charts (podem estar vazios)
    const gtLabels = (gdp.pib_total.series || []).map(r => r.year);
    const gtValues = (gdp.pib_total.series || []).map(r => r.value);
    const gpLabels = (gdp.pib_per_capita.series || []).map(r => r.year);
    const gpValues = (gdp.pib_per_capita.series || []).map(r => r.value);

    const gdpTotalCtx = document.getElementById('gdpTotalChart');
    const gdpPcCtx = document.getElementById('gdpPcChart');

    gdpTotalChart = new Chart(gdpTotalCtx, {
      type: 'line',
      data: { labels: gtLabels, datasets: [{ label: 'PIB (R$ correntes)', data: gtValues, borderColor: '#7c3aed', backgroundColor: 'rgba(124,58,237,0.1)', tension: 0.2 }] },
      options: { responsive: true, scales: { y: { ticks: { callback: v => v.toLocaleString('pt-BR') } } } }
    });

    gdpPcChart = new Chart(gdpPcCtx, {
      type: 'line',
      data: { labels: gpLabels, datasets: [{ label: 'PIB per capita (R$)', data: gpValues, borderColor: '#0ea5e9', backgroundColor: 'rgba(14,165,233,0.1)', tension: 0.2 }] },
      options: { responsive: true, scales: { y: { ticks: { callback: v => v.toLocaleString('pt-BR') } } } }
    });

    // GDP summaries
    const pcSum = gdp.pib_per_capita.summary || {};
    const tSum = gdp.pib_total.summary || {};
    document.getElementById('gdp-pc-last').textContent = fmtInt(pcSum.last_value);
    document.getElementById('gdp-pc-yoy').textContent = fmtPct(pcSum.last_yoy);
    document.getElementById('gdp-pc-cagr').textContent = fmtPct(pcSum.cagr_5y);
    document.getElementById('gdp-total-last').textContent = fmtInt(tSum.last_value);

    // Score block (se disponível)
    if (score && typeof score.score === 'number') {
      document.getElementById('score-value').textContent = score.score.toFixed(2);
      const bd = score.breakdown || [];
      const pop = bd.find(b => b.group === 'population');
      const inc = bd.find(b => b.group === 'income');
      document.getElementById('score-pop').textContent = pop ? (pop.weight * 100).toFixed(1) + '%' : '-';
      document.getElementById('score-inc').textContent = inc ? (inc.weight * 100).toFixed(1) + '%' : '-';

      // Score breakdown chart (component-level)
      const compLabels = [];
      const compValues = [];
      const compColors = [];
      const palette = {
        population: '#22c55e',
        income: '#f59e0b'
      };
      for (const group of bd) {
        for (const c of (group.components || [])) {
          compLabels.push(`${group.group} • ${c.metric}`);
          // mostrar contribuição ponderada (value_norm * weight) em 0-100
          const contrib = (Number(c.value_norm || 0) * Number(c.weight || 0)) * 100;
          compValues.push(contrib);
          compColors.push(palette[group.group] || '#64748b');
        }
      }
      const scoreCtx = document.getElementById('scoreBreakdownChart');
      if (scoreBreakdownChart) scoreBreakdownChart.destroy();
      scoreBreakdownChart = new Chart(scoreCtx, {
        type: 'bar',
        data: { labels: compLabels, datasets: [{ label: 'Contribuição p/ Score (pontos)', data: compValues, backgroundColor: compColors }] },
        options: { responsive: true, scales: { y: { beginAtZero: true, max: 100 } }, plugins: { legend: { display: false } } }
      });
    } else {
      document.getElementById('score-value').textContent = '-';
      document.getElementById('score-pop').textContent = '-';
      document.getElementById('score-inc').textContent = '-';
      if (scoreBreakdownChart) { scoreBreakdownChart.destroy(); scoreBreakdownChart = null; }
    }
    result.classList.remove('hidden');
    // Render mapa do município
    renderCityMap(name, uf);
    // Render insights
    const insList = document.getElementById('insights-list');
    const insTop = document.getElementById('insights-topn');
    if (insList) {
      insList.innerHTML = '';
      for (const b of (insights.bullets || [])) {
        const li = document.createElement('li');
        li.textContent = b;
        insList.appendChild(li);
      }
    }
    if (insTop) {
      const list = (insights.top_neighborhoods || []).filter(x => x && x.name);
      if (!list.length) {
        insTop.textContent = '';
      } else {
        // build a small table for Top 10 neighborhoods
        const tbl = document.createElement('table');
        tbl.style.width = '100%';
        tbl.style.borderCollapse = 'collapse';
        const thead = document.createElement('thead');
        thead.innerHTML = `<tr>
          <th style="text-align:left; padding:6px; border-bottom:1px solid #e2e8f0;">Bairro/Região</th>
          <th style="text-align:right; padding:6px; border-bottom:1px solid #e2e8f0;">Score</th>
          <th style="text-align:left; padding:6px; border-bottom:1px solid #e2e8f0;">Destaque</th>
        </tr>`;
        const tbody = document.createElement('tbody');
        for (const it of list) {
          const tr = document.createElement('tr');
          tr.innerHTML = `
            <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${it.name}</td>
            <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${typeof it.score === 'number' ? it.score.toFixed(2) : '-'}</td>
            <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${it.top_metric ? `${it.top_metric} ~ ${typeof it.top_metric_norm==='number' ? it.top_metric_norm.toFixed(0)+'%' : ''}` : '-'}</td>`;
          tr.style.cursor = 'pointer';
          tr.addEventListener('click', () => {
            if (cityMap && typeof it.lat === 'number' && typeof it.lon === 'number') {
              cityMap.flyTo([it.lat, it.lon], 13);
            }
          });
          tbody.appendChild(tr);
        }
        tbl.appendChild(thead);
        tbl.appendChild(tbody);
        insTop.innerHTML = '';
        insTop.appendChild(tbl);
      }
    }
    // Após busca principal, aciona comparação regional automaticamente
    try { await onNearby(); } catch (_) {}
  } catch (e) {
    errorBox.textContent = e.message || 'Falha ao buscar dados';
    errorBox.classList.remove('hidden');
    result.classList.add('hidden');
  }
}

async function onCompare() {
  const cityA = document.getElementById('cmp-city-a').value.trim();
  const ufA = document.getElementById('cmp-uf-a').value.trim();
  const cityB = document.getElementById('cmp-city-b').value.trim();
  const ufB = document.getElementById('cmp-uf-b').value.trim();
  const years = document.getElementById('years-input').value.trim();
  const cmpSection = document.getElementById('compare-result');
  const errorBox = document.getElementById('error');

  errorBox.classList.add('hidden');
  errorBox.textContent = '';

  if (!cityA || !cityB) {
    errorBox.textContent = 'Informe as duas cidades para comparar';
    errorBox.classList.remove('hidden');
    return;
  }

  const parts = [];
  parts.push(`${cityA}${ufA ? ',' + ufA : ''}`);
  parts.push(`${cityB}${ufB ? ',' + ufB : ''}`);
  const citiesParam = parts.join(';');

  try {
    const data = await fetchCompare(citiesParam, years);
    const items = data.items || [];
    document.getElementById('cmp-cities-label').textContent = parts.join(' vs ');
    const tbody = document.querySelector('#cmp-table tbody');
    tbody.innerHTML = '';
    for (const it of items) {
      const tr = document.createElement('tr');
      const popGroup = (it.breakdown || []).find(b => b.group === 'population');
      const incGroup = (it.breakdown || []).find(b => b.group === 'income');
      const popYoY = (it.population_summary && typeof it.population_summary.last_yoy_growth === 'number') ? (it.population_summary.last_yoy_growth * 100).toFixed(2) + '%' : '-';
      const popCAGR = (it.population_summary && typeof it.population_summary.cagr_5y === 'number') ? (it.population_summary.cagr_5y * 100).toFixed(2) + '%' : '-';
      const incYoY = (it.income_pc_summary && typeof it.income_pc_summary.last_yoy === 'number') ? (it.income_pc_summary.last_yoy * 100).toFixed(2) + '%' : '-';
      const incCAGR = (it.income_pc_summary && typeof it.income_pc_summary.cagr_5y === 'number') ? (it.income_pc_summary.cagr_5y * 100).toFixed(2) + '%' : '-';
      const incSource = it.income_pc_summary ? (it.income_pc_estimated ? 'Estimado (PIB total/pop)' : 'SIDRA per capita') : 'Sem dados';
      tr.innerHTML = `
        <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${it.name || '-'}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${it.uf || '-'}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${typeof it.score === 'number' ? it.score.toFixed(2) : '-'}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${popGroup ? (popGroup.weight * 100).toFixed(1) + '%' : '-'}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${incGroup ? (incGroup.weight * 100).toFixed(1) + '%' : '-'}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${popYoY}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${popCAGR}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${incYoY}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${incCAGR}</td>
        <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${incSource}</td>`;
      tbody.appendChild(tr);
    }
    // Comparison chart (scores)
    const cmpCtx = document.getElementById('cmpChart');
    const labels = items.map(it => `${it.name || '-'}${it.uf ? '/' + it.uf : ''}`);
    const scores = items.map(it => (typeof it.score === 'number') ? it.score : null);
    if (cmpChart) cmpChart.destroy();
    cmpChart = new Chart(cmpCtx, {
      type: 'bar',
      data: { labels, datasets: [{ label: 'Score (0-100)', data: scores, backgroundColor: '#3b82f6' }] },
      options: { responsive: true, scales: { y: { beginAtZero: true, max: 100 } } }
    });
    cmpSection.classList.remove('hidden');
  } catch (e) {
    errorBox.textContent = e.message || 'Falha ao comparar cidades';
    errorBox.classList.remove('hidden');
    cmpSection.classList.add('hidden');
  }
}

async function onNeighborhoods() {
  const name = document.getElementById('city-input').value.trim();
  const uf = document.getElementById('uf-input').value.trim();
  const errorBox = document.getElementById('error');
  const nbSection = document.getElementById('nb-result');
  errorBox.classList.add('hidden');
  errorBox.textContent = '';
  if (!name) {
    errorBox.textContent = 'Informe a cidade para listar bairros';
    errorBox.classList.remove('hidden');
    return;
  }
  try {
    const data = await fetchNeighborhoodScores(name, uf);
    const items = data.items || [];
    if (!items.length) {
      errorBox.textContent = 'Nenhum bairro encontrado para esta cidade (tente informar a UF ou outra cidade).';
      errorBox.classList.remove('hidden');
      nbSection.classList.add('hidden');
      return;
    }
    const top = items
      .filter(i => typeof i.score === 'number')
      .sort((a,b) => (b.score||0) - (a.score||0))
      .slice(0, 10);
    // Gráfico horizontal por score
    const labels = top.map(i => i.name || '-');
    const values = top.map(i => (typeof i.score === 'number') ? i.score : 0);
    const ctx = document.getElementById('nbChart');
    if (nbChart) nbChart.destroy();
    nbChart = new Chart(ctx, {
      type: 'bar',
      data: { labels, datasets: [{ label: 'Score (0-100)', data: values, backgroundColor: '#10b981' }] },
      options: { indexAxis: 'y', responsive: true, scales: { x: { beginAtZero: true, max: 100 } } }
    });
    // Tabela
    const tbody = document.querySelector('#nb-table tbody');
    tbody.innerHTML = '';
    for (const nb of top.slice(0, 10)) {
      const tr = document.createElement('tr');
      const detail = (nb.breakdown || []).map(b => `${b.metric}: ${(b.value_norm * 100).toFixed(0)}% (w=${(b.weight*100).toFixed(0)}%)`).join(' | ');
      tr.innerHTML = `
        <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${nb.name || '-'}</td>
        <td style=\"padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;\">${typeof nb.score === 'number' ? nb.score.toFixed(2) : '-'}</td>
        <td style=\"padding:6px; border-bottom:1px solid #e2e8f0;\">${detail || '-'}</td>`;
      tr.style.cursor = 'pointer';
      tr.addEventListener('click', () => {
        if (nbMap && typeof nb.lat === 'number' && typeof nb.lon === 'number') {
          nbMap.flyTo([nb.lat, nb.lon], 14);
        }
      });
      tbody.appendChild(tr);
    }

    // Mapa (Leaflet) - inicializa e plota Top 10
    const mapEl = document.getElementById('nb-map');
    if (mapEl) {
      if (!nbMap) {
        nbMap = L.map('nb-map');
        L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
          maxZoom: 19,
          attribution: '&copy; OpenStreetMap contributors'
        }).addTo(nbMap);
      }
      if (nbMarkersLayer) {
        nbMarkersLayer.clearLayers();
      } else {
        nbMarkersLayer = L.layerGroup().addTo(nbMap);
      }
      const bounds = [];
      for (const nb of top) {
        if (typeof nb.lat === 'number' && typeof nb.lon === 'number') {
          const marker = L.marker([nb.lat, nb.lon]).bindPopup(`<strong>${(nb.name||'-')}</strong><br/>Score: ${(nb.score||0).toFixed(2)}`);
          nbMarkersLayer.addLayer(marker);
          bounds.push([nb.lat, nb.lon]);
        }
      }
      if (bounds.length) {
        nbMap.fitBounds(bounds, { padding: [20, 20] });
      }
    }
    nbSection.classList.remove('hidden');
  } catch (e) {
    errorBox.textContent = e.message || 'Falha ao listar bairros';
    errorBox.classList.remove('hidden');
    nbSection.classList.add('hidden');
  }
}

async function onNearby() {
  const name = document.getElementById('city-input').value.trim();
  const uf = document.getElementById('uf-input').value.trim();
  const errorBox = document.getElementById('error');
  const section = document.getElementById('nearby-result');
  errorBox.classList.add('hidden');
  errorBox.textContent = '';
  if (!name) {
    errorBox.textContent = 'Informe a cidade para listar vizinhas';
    errorBox.classList.remove('hidden');
    return;
  }
  try {
    const data = await fetchNearby(name, uf, 60, 15);
    const items = data.items || [];
    const ctr = data.center || {};
    const centerEl = document.getElementById('nearby-center');
    const radiusEl = document.getElementById('nearby-radius');
    if (centerEl) centerEl.textContent = (typeof ctr.lat === 'number' && typeof ctr.lon === 'number') ? `${ctr.lat.toFixed(5)}, ${ctr.lon.toFixed(5)}` : '-';
    if (radiusEl) radiusEl.textContent = typeof data.radius_km === 'number' ? data.radius_km : '-';

    // Sem resultados: feedback claro
    if (!items.length) {
      errorBox.textContent = 'Nenhuma cidade vizinha encontrada neste raio. Tente informar a UF e/ou aumentar o raio em /api/city/nearby.';
      errorBox.classList.remove('hidden');
      section.classList.add('hidden');
      return;
    }

    // Gráfico de scores
    const labels = items.map(it => it.name || '-');
    const values = items.map(it => (typeof it.score === 'number') ? it.score : 0);
    const ctx = document.getElementById('nearbyChart');
    if (nearbyChart) nearbyChart.destroy();
    nearbyChart = new Chart(ctx, {
      type: 'bar',
      data: { labels, datasets: [{ label: 'Score (0-100)', data: values, backgroundColor: '#06b6d4' }] },
      options: { responsive: true, scales: { y: { beginAtZero: true, max: 100 } } }
    });

    // Tabela
    const tbody = document.querySelector('#nearby-table tbody');
    if (tbody) {
      tbody.innerHTML = '';
      for (const it of items) {
        const tr = document.createElement('tr');
        const ps = it.population_summary || {};
        const inc = it.income_pc_summary || {};
        const incSource = it.income_pc_summary ? (it.income_pc_estimated ? 'Estimado (PIB total/pop)' : 'SIDRA per capita') : 'Sem dados';
        tr.innerHTML = `
          <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${it.name || '-'}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${it.uf || '-'}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${typeof it.distance_km === 'number' ? it.distance_km.toFixed(2) : '-'}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${typeof it.score === 'number' ? it.score.toFixed(2) : '-'}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${fmtInt(ps.last_population)}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${fmtPct(ps.last_yoy_growth)}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${fmtPct(ps.cagr_5y)}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${fmtInt(inc.last_value)}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${fmtPct(inc.last_yoy)}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0; text-align:right;">${fmtPct(inc.cagr_5y)}</td>
          <td style="padding:6px; border-bottom:1px solid #e2e8f0;">${incSource}</td>`;
        tr.style.cursor = 'pointer';
        tr.addEventListener('click', () => {
          const map = ensureCityMap();
          if (map && typeof it.lat === 'number' && typeof it.lon === 'number') {
            map.flyTo([it.lat, it.lon], 11);
          }
        });
        tbody.appendChild(tr);
      }
    }

    // Marcadores no mapa do município
    const map = ensureCityMap();
    if (map) {
      if (cityMarkersLayer) cityMarkersLayer.clearLayers();
      const bounds = [];
      for (const it of items) {
        if (typeof it.lat === 'number' && typeof it.lon === 'number') {
          const scoreVal = (typeof it.score === 'number') ? it.score : 0;
          const name = (it.name || '-');
          const pos = [it.lat, it.lon];
          // Label como DivIcon, em pane dedicado, com popup ao clicar
          const icon = L.divIcon({
            className: 'nearby-label',
            html: `<div class="lbl-title">${name}</div><div class="lbl-score">${scoreVal.toFixed(1)}</div>`,
            iconSize: null
          });
          const labelMarker = L.marker(pos, { icon, pane: 'nearbyLabels' })
            .bindPopup(`<strong>${name}</strong><br/>Score: ${scoreVal.toFixed(2)}<br/>Dist.: ${(it.distance_km||0).toFixed(2)} km`);
          cityMarkersLayer.addLayer(labelMarker);
          bounds.push(pos);
        }
      }
      if (bounds.length) map.fitBounds(bounds, { padding: [20, 20] });
    }

    section.classList.remove('hidden');
  } catch (e) {
    errorBox.textContent = e.message || 'Falha ao listar vizinhas';
    errorBox.classList.remove('hidden');
    section.classList.add('hidden');
  }
}
window.addEventListener('DOMContentLoaded', () => {
  document.getElementById('search-btn').addEventListener('click', onSearch);
  document.getElementById('city-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') onSearch(); });
  document.getElementById('uf-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') onSearch(); });
  document.getElementById('years-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') onSearch(); });
  const compareBtn = document.getElementById('compare-btn');
  if (compareBtn) compareBtn.addEventListener('click', onCompare);
  const cmpInputs = ['cmp-city-a','cmp-uf-a','cmp-city-b','cmp-uf-b'];
  for (const id of cmpInputs) {
    const el = document.getElementById(id);
    if (el) el.addEventListener('keydown', (e) => { if (e.key === 'Enter') onCompare(); });
  }
  const nbBtn = document.getElementById('nb-btn');
  if (nbBtn) nbBtn.addEventListener('click', onNeighborhoods);

  // Navigation toolbar handlers (in-page rendering)
  const btnHome = document.getElementById('nav-home');
  if (btnHome) btnHome.addEventListener('click', onSearch);
  const btnCity = document.getElementById('nav-api-city');
  if (btnCity) btnCity.addEventListener('click', onSearch);
  const btnGdp = document.getElementById('nav-api-gdp');
  if (btnGdp) btnGdp.addEventListener('click', onSearch);
  const btnScore = document.getElementById('nav-api-score');
  if (btnScore) btnScore.addEventListener('click', onSearch);
  const btnCompare = document.getElementById('nav-api-compare');
  if (btnCompare) btnCompare.addEventListener('click', onCompare);
  const btnNbCity = document.getElementById('nav-api-nb-city');
  if (btnNbCity) btnNbCity.addEventListener('click', onNeighborhoods);
  const btnNbScore = document.getElementById('nav-api-nb-score');
  if (btnNbScore) btnNbScore.addEventListener('click', onNeighborhoods);
  const btnInsights = document.getElementById('nav-api-insights');
  if (btnInsights) btnInsights.addEventListener('click', onSearch);
  const btnNearby = document.getElementById('nav-api-nearby');
  if (btnNearby) btnNearby.addEventListener('click', onNearby);
});

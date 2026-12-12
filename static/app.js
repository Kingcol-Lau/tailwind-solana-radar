const $ = s => document.querySelector(s);
const fmt$ = v => v >= 1e12 ? '$' + (v/1e12).toFixed(2) + 'T'
  : v >= 1e9 ? '$' + (v/1e9).toFixed(1) + 'B'
  : v >= 1e6 ? '$' + (v/1e6).toFixed(1) + 'M'
  : '$' + Math.round(v).toLocaleString();
const pct = v => (v >= 0 ? '+' : '') + v.toFixed(1) + '%';
let DATA = null;

async function load() {
  DATA = await (await fetch('/api/overview')).json();
  const badge = $('#mode');
  badge.textContent = DATA.mode === 'live' ? '● LIVE DATA' : '● SAMPLE DATA';
  badge.className = 'badge' + (DATA.mode === 'live' ? ' live' : '');
  $('#mode-note').textContent = DATA.mode_note + '  Updated ' +
    new Date(DATA.generated_at).toLocaleTimeString();

  const g = DATA.global || {};
  $('#kpis').innerHTML = [
    ['Global market cap', fmt$(g.total_market_cap_usd || 0)],
    ['24h change', pct(g.market_cap_change_24h || 0)],
    ['SOL dominance', (g.sol_dominance || 0).toFixed(1) + '%'],
    ['Pools tracked', DATA.pools.length],
    ['Newborn (<24h)', DATA.stages.newborn || 0],
  ].map(([k, v]) => `<div class="kpi"><span>${k}</span><b>${v}</b></div>`).join('');

  const max = Math.max(1, ...DATA.narratives.map(n => Math.abs(n.change_24h)));
  $('#narratives').innerHTML = DATA.narratives.slice(0, 8).map(n => {
    const w = Math.abs(n.change_24h) / max * 50;
    const left = n.change_24h >= 0 ? 50 : 50 - w;
    const color = n.change_24h >= 0 ? '#3ddc97' : '#ff6b81';
    return `<div class="narr"><div>${n.name}<br><span class="sig">${n.signal}</span></div>
      <div class="bar"><i style="left:${left}%;width:${w}%;background:${color}"></i></div>
      <div class="${n.change_24h >= 0 ? 'pos' : 'neg'}">${pct(n.change_24h)}</div></div>`;
  }).join('');

  $('#stages').innerHTML = ['newborn', 'heating', 'established', 'fading'].map(s =>
    `<div class="stage"><b>${DATA.stages[s] || 0}</b><span>${s}</span></div>`).join('');

  $('#pools tbody').innerHTML = DATA.pools.map(p => `<tr>
    <td><b>${p.symbol}</b> <span style="color:#93a0c2">${p.name} · ${p.dex}</span></td>
    <td><span class="pill ${p.stage}">${p.stage}</span></td>
    <td class="health">${p.health.toFixed(0)}</td>
    <td>$${p.price_usd < 0.01 ? p.price_usd.toPrecision(2) : p.price_usd.toFixed(4)}</td>
    <td>${fmt$(p.reserve_usd)}</td><td>${fmt$(p.volume_24h_usd)}</td>
    <td>${p.turnover}×</td><td>${Math.round(p.buy_ratio * 100)}%</td>
    <td class="${p.price_change_24h >= 0 ? 'pos' : 'neg'}">${pct(p.price_change_24h)}</td>
    <td>${p.age_hours >= 48 ? Math.round(p.age_hours / 24) + 'd' : Math.round(p.age_hours) + 'h'}</td>
  </tr>`).join('');

  $('#recap').textContent = DATA.recap;
}

$('#copy').onclick = async () => {
  await navigator.clipboard.writeText(DATA.recap);
  $('#copy').textContent = 'Copied ✓';
  setTimeout(() => $('#copy').textContent = 'Copy recap', 1600);
};

$('#card').onclick = () => {
  const c = $('#sharecard'), x = c.getContext('2d');
  const grad = x.createLinearGradient(0, 0, 1200, 675);
  grad.addColorStop(0, '#0a0f1e'); grad.addColorStop(1, '#123524');
  x.fillStyle = grad; x.fillRect(0, 0, 1200, 675);
  x.fillStyle = '#14f195'; x.font = 'bold 54px system-ui';
  x.fillText('Tailwind · Solana Long-Tail Recap', 60, 100);
  x.fillStyle = '#e8ecf8'; x.font = '30px system-ui';
  DATA.recap.split('\n').slice(1, 7).forEach((line, i) => {
    let text = line; while (x.measureText(text).width > 1080) text = text.slice(0, -2);
    x.fillText(text, 60, 180 + i * 62);
  });
  x.fillStyle = '#93a0c2'; x.font = '24px system-ui';
  x.fillText('Data: CoinGecko API · On-chain: GeckoTerminal · Not financial advice', 60, 625);
  const a = document.createElement('a');
  a.download = 'tailwind-recap.png'; a.href = c.toDataURL('image/png'); a.click();
};

$('#check').onclick = async () => {
  const addr = $('#wallet').value.trim();
  const out = $('#wallet-result');
  out.textContent = 'Reading Solana mainnet…';
  try {
    const r = await (await fetch('/api/wallet?address=' + encodeURIComponent(addr))).json();
    if (r.error) throw new Error(r.error);
    out.innerHTML = `<p><b>${r.sol_balance.toFixed(4)} SOL</b> · ${r.token_accounts} token accounts held.</p>` +
      (r.longtail_overlap.length
        ? '<p>Long-tail exposure in tracked pools:</p><ul>' + r.longtail_overlap.map(o =>
            `<li>${o.symbol} — health ${o.health?.toFixed(0)}, stage ${o.stage}</li>`).join('') + '</ul>'
        : '<p>No overlap with currently tracked long-tail pools.</p>');
  } catch (e) { out.textContent = 'Error: ' + e.message; }
};

load().catch(e => { $('#mode-note').textContent = 'Failed to load: ' + e.message; });

// Fortuna cez JSON API stránky (rovnaké volania ako stránka zápasu), bez otvárania stránok zápasov a klikania.
// Spustiť raz na ľubovoľnej VEREJNEJ stránke www.ifortuna.sk: vytvorí window.__fort.
// Použitie: await window.__fort(["anglicko/1-anglicko-1/chelsea-liverpool", ...], 20)
//   1. údaj: cesty zápasov za /stavkovanie/futbal/ (z odkazov na stránke súťaže, krok 2 skillu); najviac 6 naraz
//   2. údaj: odstup medzi zápasmi v sekundách (predvolene 20 = Crawl-delay z robots.txt; zníženie je rozhodnutie používateľa)
// Vráti riadky F|… v tom istom formáte ako fortuna_zapas.js (kurzy_import.py ich prijme bezo zmeny).
window.__fort = async (PATHS, GAP = 20) => {
  const API = 'https://api.ifortuna.sk/offer';
  const ID = {f:['hv','kn','ko','hu'], s:['h7','kr','ks','gg'], c:['0i','0j','0k','0e'], y:['hb','l5','l6','gj'],
              r:['h5','kp','kq','gd'], o:['h3','kx','ky','gh']};  // spolu, domáci, hostia, 1X2
  const W = ms => new Promise(r => setTimeout(r, ms));
  const p2 = n => String(n).padStart(2, '0');
  const stamp = t => `${t.getFullYear()}-${p2(t.getMonth()+1)}-${p2(t.getDate())} ${p2(t.getHours())}:${p2(t.getMinutes())}`;
  const out = [];
  if (PATHS.length > 6) return 'STOP: najviac 6 zápasov na jedno volanie';
  for (const [n, path] of PATHS.entries()) {
    const slug = path.split('/').pop();
    const get = async url => {
      const r = await fetch(url);
      if (r.status !== 200) { out.push(`STOP: ${slug}, stav ${r.status} (neobchádzať)`); return null; }
      return r;
    };
    const idr = await get(`${API}/seo/api/v1_0/fixture/${slug}/id`); if (!idr) break;
    const id = (await idr.text()).trim();
    const fr = await get(`${API}/structure/api/v1_0/fixture/${id}`); if (!fr) break;
    const fx = await fr.json();
    const mr = await get(`${API}/markets/api/v1_0/fixture/${id}/markets`); if (!mr) break;
    const markets = await mr.json();
    const home = (fx.participants.find(p => p.type === 'HOME') || {}).name || '';
    const away = (fx.participants.find(p => p.type === 'AWAY') || {}).name || '';
    const byType = {};
    for (const m of markets) (byType[m.marketTypeId] = byType[m.marketTypeId] || []).push(m);
    const open = m => m.outcomes.filter(o => o.displayType === 'OPEN' && o.odds > 1);
    const ou = typ => {
      const L = {};
      for (const m of byType['ufo:mtyp:00-' + typ] || []) for (const o of open(m)) {
        const r = o.name.match(/^(Menej|Viac) ako (\d+\.5)$/);
        if (r) (L[r[2]] = L[r[2]] || {})[r[1]] = o.odds;
      }
      return Object.keys(L).sort((a, b) => a - b).filter(l => L[l].Viac && L[l].Menej).map(l => `${l}:${L[l].Viac.toFixed(2)}/${L[l].Menej.toFixed(2)}`).join(',');
    };
    const x12 = typ => {
      const m = (byType['ufo:mtyp:00-' + typ] || [])[0];
      if (!m) return '';
      const o = open(m), v = k => (o.find(x => k.includes(x.name)) || {}).odds;
      const p = [v(['1']), v(['Rovnako', 'X', 'Remíza']), v(['2'])];
      return p.every(Boolean) ? p.map(v => v.toFixed(2)).join("/") : "";
    };
    const parts = [];
    for (const [mk, [t, h, a, x]] of Object.entries(ID))
      for (const [k, val] of [['t', ou(t)], ['h', ou(h)], ['a', ou(a)], ['x', x12(x)]]) if (val) parts.push(`${mk}${k}=${val}`);
    const line = ['F', slug, home, away, stamp(new Date(fx.startDatetime)), stamp(new Date()), parts.join(';')].join('|');
    let x = 2166136261; for (let i = 0; i < line.length; i++) x = Math.imul(x ^ line.charCodeAt(i), 16777619) >>> 0;
    out.push(line + '|' + x.toString(16));
    if (n < PATHS.length - 1) await W(GAP * 1000);
  }
  return out.join('\n');
};
'pripravené'

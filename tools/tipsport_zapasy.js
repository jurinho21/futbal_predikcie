// Zdroj pravdy je táto kópia v tools/ (pridané strely spolu a ofsajdy); kópia v skille ich nečíta.
// Spustiť na ľubovoľnej VEREJNEJ stránke www.tipsport.sk. Celý súbor sa spustí raz: vytvorí window.__tip.
// Potom pre každú dávku z kurzy_plan.py: await window.__tip([["liga","číslo",true], …])   (najviac 6 zápasov)
// Tretí údaj: true = zápas ešte nemá uložené kurzy (ráta sa do pravidla o prázdnych zápasoch).
window.__prazdne = {};
window.__tip = async (DAVKA) => {
  const W = ms => new Promise(r => setTimeout(r, ms));
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const p2 = n => String(n).padStart(2, '0');
  const stamp = t => `${t.getFullYear()}-${p2(t.getMonth()+1)}-${p2(t.getDate())} ${p2(t.getHours())}:${p2(t.getMinutes())}`;
  const KIND = [['f', /faul/i], ['s', /(striel|strel).* na br[áa]nu/i], ['c', /roh/i], ['y', /žlt/i],
    ['r', /striel(?!.*(na br|mimo|žrd|konštrukc|hlavou|pokutov))/i], ['o', /ofsajd/i]];   // r = strely spolu, o = ofsajdy
  const SKIP = /polčas|hráč(?!.*člen)|handicap|každý tím|presný|rozmedzie|párny|nepárny|\d+\s*[.-]\s*minút|\balebo\b|\ba zároveň\b/i;
  const out = [];
  if (DAVKA.length > 6) return 'STOP: najviac 6 zápasov na jedno volanie';
  for (const [liga, id, novy] of DAVKA) {
    if (novy && window.__prazdne[liga] >= 2) { out.push(`# preskočené ${liga} ${id}: dva zápasy po sebe bez trhov`); continue; }
    const r = await fetch(`/rest/offer/v3/matches/${id}?fromResults=false&ticketBuilderId=1`);
    if (r.status !== 200 || !/json/.test(r.headers.get('content-type') || '')) { out.push(`STOP: zápas ${id}, stav ${r.status} (neobchádzať)`); break; }
    const m = (await r.json()).match;
    const [n1, n2] = clean(m.nameFull).split(' - ');
    const home = clean(m.participantHome) || n1, away = clean(m.participantVisiting) || n2;
    const got = {}, ou = {}, conflicts = new Set();
    for (const t of m.eventTables || []) {
      const bare = clean(clean(t.name).replace(/\([^)]*\)/g, ''));
      const kind = KIND.find(k => k[1].test(bare));
      if (!kind || SKIP.test(bare)) continue;
      const mk = kind[0];
      for (const b of t.boxes || []) {
        const cells = (b.cells || []).filter(c => c.active !== false && c.odd > 1);
        const names = cells.map(c => clean(c.name));
        if (/^(Kto |Komu |Viac |Tím s )/i.test(bare)) {   // 1X2
          if (cells.length === 3 && /rovnako|remíza/i.test(names[1])) got[mk + 'x'] = cells.map(c => c.odd).join('/');
          continue;
        }
        if (!/^Počet /i.test(bare)) continue;
        const where = `${bare} ${clean(b.name)}`;
        const isH = where.includes(home), isA = where.includes(away);
        const teamTable = /tímu/i.test(bare);
        const side = isH && !isA ? 'h' : isA && !isH ? 'a' : (!teamTable && !isH && !isA && /v zápase/i.test(bare)) ? 't' : null;
        if (!side) continue;
        cells.forEach(c => {   // každá línia býva vo vlastnom boxe, preto sa skladajú za celý zápas
          const x = clean(c.name).match(/^(Menej|Viac) ako (\d+\.5)$/);
          if (!x) return;
          const row = ((ou[mk + side] = ou[mk + side] || {})[x[2]] = ou[mk + side][x[2]] || {});
          if (row[x[1]] && row[x[1]] !== c.odd) conflicts.add(`${mk}${side} ${x[2]}`);
          row[x[1]] = c.odd;
        });
      }
    }
    for (const [k, lines] of Object.entries(ou)) {
      const s = Object.keys(lines).sort((a, b) => a - b).filter(l => lines[l].Viac && lines[l].Menej && !conflicts.has(`${k} ${l}`)).map(l => `${l}:${lines[l].Viac}/${lines[l].Menej}`).join(',');
      if (s) got[k] = s;
    }
    if (conflicts.size) out.push(`# POZOR ${id}: dva rôzne kurzy na tú istú stávku: ${[...conflicts].join(', ')}`);
    const start = (m.dateClosed || '').slice(0, 16).replace('T', ' ');
    const line = ['T', String(m.id), home, away, start, stamp(new Date()), Object.entries(got).map(([k, v]) => `${k}=${v}`).join(';')].join('|');
    let x = 2166136261; for (let i = 0; i < line.length; i++) x = Math.imul(x ^ line.charCodeAt(i), 16777619) >>> 0;
    out.push(line + '|' + x.toString(16));
    if (Object.keys(got).length) window.__prazdne[liga] = 0;
    else if (novy) window.__prazdne[liga] = (window.__prazdne[liga] || 0) + 1;
    await W(4000);
  }
  return out.join('\n');
};
'pripravené'

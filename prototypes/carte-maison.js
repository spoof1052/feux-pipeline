// Prototype du moteur de carte maison : à exécuter dans un onglet vierge (aperçu seulement).
(async function () {
  const SITE = "https://spoof1052.github.io/feux-pipeline/";
  const GEO = "https://raw.githubusercontent.com/gregoiredavid/france-geojson/master/";
  const API = "https://geo.api.gouv.fr/";
  const JOUR_ZERO = Date.parse("2000-01-01T00:00:00Z");
  const SEUIL = 5;
  // Rampe des braises : du jaune au rouge sombre (comme les points aimés par Titouan).
  const RAMPE = ["#f7d35c", "#f4a53b", "#ec7030", "#d6452b", "#9e2b2b"];
  const BORNES = [2, 5, 15, 50];

  document.open();
  document.write(`<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Carte des feux · prototype</title>
<style>
@font-face { font-family: Geist; src: url(${SITE}geist.woff2) format("woff2"); font-weight: 100 900; }
:root { --fond:#26282c; --terre:#2f3236; --trait:#45484f; --trait-fort:#6b6f78; --texte:#ecebe9; --texte2:#a3a19d; --vide:#3a3d43; --accent:#f4a53b; }
* { box-sizing: border-box; }
body { margin:0; background:#1d1f22; color:var(--texte); font-family: Geist, system-ui, sans-serif; }
.app { display:grid; grid-template-columns: 1fr 320px; gap:0; height:100vh; max-height:760px; margin:0 auto; max-width:1200px; padding:16px; }
.scene { position:relative; background:var(--fond); border-radius:18px 0 0 18px; overflow:hidden; }
.scene svg, .scene canvas { position:absolute; inset:0; width:100%; height:100%; }
.scene canvas { pointer-events:none; }
.zone { fill: var(--terre); stroke: var(--trait); stroke-width: 0.8; vector-effect: non-scaling-stroke; cursor: pointer; transition: fill .2s; }
.zone:hover { fill: #383b41; }
.zone.active { fill: #34373c; stroke: var(--trait-fort); stroke-width: 1.4; cursor: default; }
.contexte { fill: #2a2c30; stroke: #34363b; stroke-width: .6; vector-effect: non-scaling-stroke; }
.fil { position:absolute; top:16px; left:18px; display:flex; gap:6px; align-items:center; font-size:13px; z-index:2; }
.fil button { all:unset; cursor:pointer; color:var(--texte2); padding:5px 10px; border-radius:999px; background:rgba(255,255,255,.04); }
.fil button:hover { color:var(--texte); background:rgba(255,255,255,.09); }
.fil button[aria-current] { color:#1d1f22; background:var(--texte); font-weight:600; cursor:default; }
.fil span { color:#5d6068; }
.bulle { position:absolute; pointer-events:none; z-index:3; background:rgba(20,21,24,.94); border:1px solid #3e4148; border-radius:10px; padding:8px 11px; font-size:12.5px; line-height:1.45; display:none; max-width:240px; }
.bulle b { font-weight:600; }
.echelle { position:absolute; left:18px; bottom:16px; display:flex; gap:10px; align-items:center; font-size:11.5px; color:var(--texte2); z-index:2; }
.echelle i { display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:4px; vertical-align:-1px; }
aside { background:#202226; border-radius:0 18px 18px 0; padding:22px 20px; display:flex; flex-direction:column; gap:14px; border-left:1px solid #2e3035; overflow:auto; }
aside .niveau { font-size:11px; letter-spacing:.12em; text-transform:uppercase; color:var(--texte2); }
aside h1 { margin:0; font-size:26px; font-weight:700; letter-spacing:-.02em; line-height:1.1; }
.chiffres { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
.chiffre { background:#26282d; border-radius:12px; padding:10px 12px; }
.chiffre b { display:block; font-size:22px; font-weight:700; color:var(--accent); letter-spacing:-.02em; }
.chiffre small { color:var(--texte2); font-size:11.5px; }
.liste { display:flex; flex-direction:column; gap:2px; }
.liste h2 { font-size:12px; font-weight:500; color:var(--texte2); margin:4px 0 6px; }
.liste button { all:unset; cursor:pointer; display:grid; grid-template-columns: 1fr auto; gap:8px; align-items:center; padding:7px 9px; border-radius:8px; font-size:13.5px; position:relative; }
.liste button:hover { background:#2a2c31; }
.liste button .barre { position:absolute; left:9px; bottom:3px; height:2px; border-radius:2px; background:var(--accent); opacity:.55; }
.liste button em { font-style:normal; color:var(--texte2); font-variant-numeric: tabular-nums; font-size:12.5px; }
.reglages { display:flex; gap:8px; }
.reglages select { flex:1; background:#26282d; color:var(--texte); border:1px solid #34363b; border-radius:8px; padding:6px 8px; font:inherit; font-size:13px; }
.charge { position:absolute; inset:0; display:grid; place-items:center; color:var(--texte2); font-size:13px; z-index:4; background:var(--fond); transition:opacity .3s; }
</style></head><body>
<div class="app"><div class="scene" id="scene"><svg id="svg"><g id="monde"><g id="ctx"></g><g id="zones"></g></g></svg><canvas id="points"></canvas>
<nav class="fil" id="fil"></nav><div class="bulle" id="bulle"></div>
<div class="echelle" id="echelle"></div><div class="charge" id="charge">Chargement des contours et des feux…</div></div>
<aside><div class="reglages"><select id="annee"></select><select id="feux"><option value="grands">Grands feux</option><option value="tous">Tous les feux</option></select></div>
<div><div class="niveau" id="niveau">Pays</div><h1 id="titre">France</h1></div>
<div class="chiffres"><div class="chiffre"><b id="km2">–</b><small>km² en feu (cumulés)</small></div><div class="chiffre"><b id="jours">–</b><small>jours avec du feu</small></div></div>
<div class="liste" id="liste"></div></aside></div></body></html>`);
  document.close();

  await new Promise((ok, ko) => { const s = document.createElement("script"); s.src = "https://cdn.jsdelivr.net/npm/d3@7/dist/d3.min.js"; s.onload = ok; s.onerror = ko; document.head.appendChild(s); });
  const d3 = window.d3;
  const $ = (id) => document.getElementById(id);
  const json = (u) => fetch(u).then((r) => { if (!r.ok) throw new Error(u + " " + r.status); return r.json(); });

  // --- Données ---------------------------------------------------------------------------
  const [regions, deps, depsInfo, index] = await Promise.all([
    json(GEO + "regions-version-simplifiee.geojson"),
    json(GEO + "departements-version-simplifiee.geojson"),
    json(API + "departements?fields=code,nom,codeRegion"),
    json(SITE + "donnees/explorer/mailles/index.json"),
  ]);
  const tuiles = await Promise.all(index.map((n) => json(SITE + "donnees/explorer/mailles/" + n + ".json")));
  const regionDe = Object.fromEntries(depsInfo.map((d) => [d.code, d.codeRegion]));
  // Métropole seulement (les DROM ont leur propre carte plus tard).
  regions.features = regions.features.filter((f) => +f.properties.code >= 11);
  deps.features = deps.features.filter((f) => f.properties.code.length === 2 && !f.properties.code.startsWith("97"));
  const france = { type: "FeatureCollection", features: regions.features };

  const annees = new Set();
  tuiles.forEach((t) => t.j.forEach((j) => annees.add(new Date(JOUR_ZERO + j * 864e5).getUTCFullYear())));
  [...annees].sort((a, b) => b - a).forEach((a) => $("annee").add(new Option(a, a)));
  $("annee").value = annees.has(2025) ? "2025" : $("annee").options[0].value;

  // Mailles retenues : une par maille-jour, avec sa position, son jour et la taille de son feu.
  let mailles = [];
  function filtrer() {
    const annee = +$("annee").value, grands = $("feux").value === "grands";
    mailles = [];
    tuiles.forEach((t) => {
      for (let k = 0; k < t.j.length; k++) {
        if (grands && t.e[k] < SEUIL) continue;
        if (t.a[k] === 1 || t.a[k] === 2) continue; // brûlages agricoles et écobuages écartés
        const d = new Date(JOUR_ZERO + t.j[k] * 864e5);
        if (d.getUTCFullYear() !== annee) continue;
        mailles.push({ lat: t.lat[k] + 0.005, lon: t.lon[k] + 0.005, j: t.j[k], e: t.e[k], ep: t.ep[k] });
      }
    });
  }

  // --- Projection fixe : Lambert-93 (conique conforme), la projection officielle française --
  const scene = $("scene"), svg = d3.select("#svg"), monde = d3.select("#monde"), canvas = $("points");
  const W = scene.clientWidth, H = scene.clientHeight, dpr = window.devicePixelRatio || 1;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const ctx = canvas.getContext("2d");
  const proj = d3.geoConicConformal().parallels([44, 49]).rotate([-3, 0]).fitExtent([[30, 60], [W - 30, H - 40]], france);
  const chemin = d3.geoPath(proj);

  // Vue courante : transformation (k, x, y) appliquée aux tracés et aux points.
  let vue = { k: 1, x: 0, y: 0 };
  function cadrer(feature) {
    const [[x0, y0], [x1, y1]] = chemin.bounds(feature);
    const k = Math.min(150, 0.86 / Math.max((x1 - x0) / W, (y1 - y0) / (H - 40)));
    return { k, x: W / 2 - k * (x0 + x1) / 2, y: (H + 20) / 2 - k * (y0 + y1) / 2 };
  }

  // --- Niveaux : France > région > département > commune ----------------------------------
  // pile : [{type, feature, nom, enfants}]
  let pile = [];
  const cacheCommunes = {};
  async function enfantsDe(n) {
    if (n.type === "pays") return regions.features.map((f) => ({ type: "region", feature: f, nom: f.properties.nom, code: f.properties.code }));
    if (n.type === "region") return deps.features.filter((f) => regionDe[f.properties.code] === n.code).map((f) => ({ type: "departement", feature: f, nom: f.properties.nom, code: f.properties.code }));
    if (n.type === "departement") {
      cacheCommunes[n.code] = cacheCommunes[n.code] || json(API + "departements/" + n.code + "/communes?format=geojson&geometry=contour&fields=nom,code");
      const c = await cacheCommunes[n.code];
      return c.features.map((f) => ({ type: "commune", feature: f, nom: f.properties.nom, code: f.properties.code }));
    }
    return [];
  }
  const NOM_NIVEAU = { pays: "Pays", region: "Région", departement: "Département", commune: "Commune" };

  // Rattache chaque maille à l'une des zones (test rapide par emprise, puis point dans polygone).
  function repartir(zones, liste) {
    const boites = zones.map((z) => d3.geoBounds(z.feature));
    zones.forEach((z) => { z.mailles = []; });
    liste.forEach((m) => {
      for (let i = 0; i < zones.length; i++) {
        const b = boites[i];
        if (m.lon < b[0][0] || m.lon > b[1][0] || m.lat < b[0][1] || m.lat > b[1][1]) continue;
        if (d3.geoContains(zones[i].feature, [m.lon, m.lat])) { zones[i].mailles.push(m); break; }
      }
    });
  }

  // --- Points : grille régulière de points, chacun résume les feux de sa cellule ------------
  // Espacement fixe à l'écran (7 px) : la grille s'affine à chaque niveau, jusqu'à la maille
  // de 1 km. Les cellules sans feu restent des points sombres (le motif de fond).
  const ESPACE = 8;
  let grille = []; // {x, y (écran à vue courante), mj, mailles}
  let pasEcran = ESPACE; // espacement des points à l'écran (plus grand au niveau commune)
  function construireGrille() {
    const n = pile[pile.length - 1];
    const zone = n.feature || france;
    // Jamais plus fin que la maille de 1 km (0,01°) : au niveau commune, un point par maille.
    const pasMaille = Math.abs(proj([3.01, 46.5])[0] - proj([3, 46.5])[0]);
    const pas = Math.max(ESPACE / vue.k, pasMaille); // en pixels de projection
    pasEcran = pas * vue.k;
    const [[x0, y0], [x1, y1]] = chemin.bounds(zone);
    const cellules = new Map();
    n.mailles.forEach((m) => {
      const p = proj([m.lon, m.lat]);
      const i = Math.floor(p[0] / pas), j = Math.floor(p[1] / pas), cle = i + "_" + j;
      const c = cellules.get(cle) || cellules.set(cle, { i, j, mj: 0, mailles: [], jours: new Set() }).get(cle);
      c.mj++; c.mailles.push(m); c.jours.add(m.j);
    });
    grille = [];
    for (let i = Math.floor(x0 / pas); i <= Math.ceil(x1 / pas); i++) {
      for (let j = Math.floor(y0 / pas); j <= Math.ceil(y1 / pas); j++) {
        const cx = (i + 0.5) * pas, cy = (j + 0.5) * pas, c = cellules.get(i + "_" + j);
        if (!c && !d3.geoContains(zone, proj.invert([cx, cy]))) continue;
        grille.push({ px: cx, py: cy, mj: c ? c.mj : 0, cellule: c });
      }
    }
  }
  function couleur(mj) { return RAMPE[BORNES.filter((b) => mj >= b).length]; }
  function dessiner(alpha = 1) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.globalAlpha = alpha;
    const r0 = Math.min(ESPACE * 0.16, 2.5);
    for (const g of grille) {
      const x = vue.x + vue.k * g.px, y = vue.y + vue.k * g.py;
      if (x < -10 || y < -10 || x > W + 10 || y > H + 10) continue;
      if (!g.mj) { ctx.fillStyle = "#3a3d43"; ctx.beginPath(); ctx.arc(x, y, r0, 0, 7); ctx.fill(); continue; }
      const r = pasEcran > ESPACE * 1.5 ? pasEcran * 0.38 : Math.min(ESPACE * 0.48, r0 + 1.1 + Math.sqrt(g.mj) * 0.55);
      ctx.fillStyle = couleur(g.mj);
      ctx.shadowColor = couleur(g.mj); ctx.shadowBlur = g.mj >= 15 ? 8 : 3;
      ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill();
      ctx.shadowBlur = 0;
    }
    ctx.globalAlpha = 1;
  }

  // --- Rendu d'un niveau -----------------------------------------------------------------
  const fmt = (v) => Math.round(v).toLocaleString("fr-FR");
  function jourFr(j) { return new Date(JOUR_ZERO + j * 864e5).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }); }

  function majPanneau(n) {
    $("niveau").textContent = NOM_NIVEAU[n.type];
    $("titre").textContent = n.nom;
    $("km2").textContent = fmt(n.mailles.length);
    $("jours").textContent = fmt(new Set(n.mailles.map((m) => m.j)).size);
    const l = $("liste"); l.innerHTML = "";
    if (!n.enfants.length) {
      const h = document.createElement("h2"); h.textContent = n.mailles.length ? "Jours de feu" : "Aucun feu détecté sur cette période"; l.appendChild(h);
      const parJour = d3.rollups(n.mailles, (v) => v.length, (m) => m.j).sort((a, b) => a[0] - b[0]);
      parJour.slice(-12).forEach(([j, v]) => { const b = document.createElement("button"); b.innerHTML = `<span>${jourFr(j)}</span><em>${v} km²</em>`; l.appendChild(b); });
      return;
    }
    const h = document.createElement("h2"); h.textContent = { region: "Régions", departement: "Départements", commune: "Communes" }[n.enfants[0].type] + " les plus touchées"; l.appendChild(h);
    const tries = n.enfants.filter((e) => e.mailles.length).sort((a, b) => b.mailles.length - a.mailles.length).slice(0, 12);
    const max = tries.length ? tries[0].mailles.length : 1;
    tries.forEach((e) => {
      const b = document.createElement("button");
      b.innerHTML = `<span>${e.nom}</span><em>${fmt(e.mailles.length)} km²</em><i class="barre" style="width:${Math.max(4, 70 * e.mailles.length / max)}%"></i>`;
      b.onclick = () => descendre(e); l.appendChild(b);
    });
    if (!tries.length) { const p = document.createElement("h2"); p.textContent = "Aucun feu détecté sur cette période"; l.appendChild(p); }
  }

  function majFil() {
    const f = $("fil"); f.innerHTML = "";
    pile.forEach((n, i) => {
      if (i) { const s = document.createElement("span"); s.textContent = "›"; f.appendChild(s); }
      const b = document.createElement("button"); b.textContent = n.nom;
      if (i === pile.length - 1) b.setAttribute("aria-current", "page"); else b.onclick = () => remonter(i);
      f.appendChild(b);
    });
  }

  function tracer(n) {
    // Contexte : la zone parente et ses voisines, en retrait.
    const parent = pile.length > 1 ? pile[pile.length - 2] : null;
    monde.select("#ctx").selectAll("path").data(parent ? parent.enfants.filter((e) => e !== n) : [], (d) => d.code)
      .join("path").attr("class", "contexte").attr("d", (d) => chemin(d.feature));
    const zones = n.enfants.length ? n.enfants : [n];
    monde.select("#zones").selectAll("path").data(zones, (d) => d.type + d.code)
      .join("path").attr("class", (d) => "zone" + (d === n ? " active" : "")).attr("d", (d) => chemin(d.feature))
      .on("click", (ev, d) => { if (d !== n) descendre(d); })
      .on("mousemove", (ev, d) => bulle(ev, `<b>${d.nom}</b><br>${fmt(d.mailles.length)} km² en feu` + (d !== n ? "<br><span style='color:#a3a19d'>Cliquez pour zoomer</span>" : "")))
      .on("mouseleave", () => { $("bulle").style.display = "none"; });
  }

  function bulle(ev, html) {
    const b = $("bulle"), r = scene.getBoundingClientRect();
    b.innerHTML = html; b.style.display = "block";
    const x = ev.clientX - r.left + 14, y = ev.clientY - r.top + 14;
    b.style.left = Math.min(x, W - 250) + "px"; b.style.top = Math.min(y, H - 80) + "px";
  }

  let enCours = false;
  function animer(cible) {
    return new Promise((ok) => {
      const i = d3.interpolate([vue.x, vue.y, vue.k], [cible.x, cible.y, cible.k]);
      const t0 = performance.now(), duree = 750;
      function pas(t) {
        const u = Math.min(1, (t - t0) / duree), e = d3.easeCubicInOut(u), v = i(e);
        vue = { x: v[0], y: v[1], k: v[2] };
        monde.attr("transform", `translate(${vue.x},${vue.y}) scale(${vue.k})`);
        dessiner(1 - 0.75 * Math.sin(Math.PI * u));
        if (u < 1) requestAnimationFrame(pas); else ok();
      }
      requestAnimationFrame(pas);
    });
  }

  async function afficher(n, anime = true) {
    enCours = true;
    n.enfants = await enfantsDe(n);
    repartir(n.enfants, n.mailles);
    tracer(n); majFil(); majPanneau(n);
    const cible = n.feature ? cadrer(n.feature) : { k: 1, x: 0, y: 0 };
    if (anime) await animer(cible); else { vue = cible; monde.attr("transform", `translate(${vue.x},${vue.y}) scale(${vue.k})`); }
    construireGrille(); dessiner();
    enCours = false;
  }
  async function descendre(enfant) {
    if (enCours) return;
    pile.push(enfant);
    await afficher(enfant);
  }
  async function remonter(i) {
    if (enCours) return;
    pile = pile.slice(0, i + 1);
    await afficher(pile[i]);
  }

  // Survol et clic sur un point de feu : bulle détaillée ; le clic descend d'un niveau.
  function pointSous(ev) {
    const r = scene.getBoundingClientRect(), x = ev.clientX - r.left, y = ev.clientY - r.top;
    let best = null, dmin = Math.max(ESPACE, pasEcran) * 0.7;
    for (const g of grille) {
      if (!g.mj) continue;
      const d = Math.hypot(vue.x + vue.k * g.px - x, vue.y + vue.k * g.py - y);
      if (d < dmin) { dmin = d; best = g; }
    }
    return best;
  }
  svg.on("mousemove.points", (ev) => {
    const g = pointSous(ev);
    if (!g) return;
    const c = g.cellule, jours = [...c.jours].sort((a, b) => a - b);
    const gros = c.mailles.reduce((a, m) => (m.e > a ? m.e : a), 0);
    bulle(ev, `<b>${fmt(c.mj)} km² en feu</b><br>${jours.length > 1 ? "du " + jourFr(jours[0]) + "<br>au " + jourFr(jours[jours.length - 1]) : "le " + jourFr(jours[0])}<br>Plus grand feu : ${fmt(gros)} km²`);
  });
  svg.on("click.points", (ev) => {
    const g = pointSous(ev), n = pile[pile.length - 1];
    if (!g || !n.enfants.length) return;
    const m = g.cellule.mailles[0];
    const e = n.enfants.find((z) => d3.geoContains(z.feature, [m.lon, m.lat]));
    if (e) { ev.stopPropagation(); descendre(e); }
  }, true);
  // Clic sur la mer : on remonte d'un niveau.
  svg.on("click.fond", (ev) => { if (ev.target === svg.node() && pile.length > 1) remonter(pile.length - 2); });

  // Légende.
  const lib = ["1", "2–4", "5–14", "15–49", "50 et plus"];
  $("echelle").innerHTML = "<span>km² en feu par point</span>" + RAMPE.map((c, i) => `<span><i style="background:${c}"></i>${lib[i]}</span>`).join("");

  async function recommencer() {
    filtrer();
    const racine = { type: "pays", nom: "France", feature: null, mailles: mailles.filter((m) => d3.geoContains(france, [m.lon, m.lat])) };
    const chemins = pile.slice(1);
    pile = [racine];
    await afficher(racine, false);
    for (const n of chemins) { // garde la zone affichée quand on change d'année
      const e = pile[pile.length - 1].enfants.find((z) => z.code === n.code);
      if (!e) break; pile.push(e); await afficher(e, false);
    }
  }
  $("annee").onchange = recommencer; $("feux").onchange = recommencer;
  await recommencer();
  $("charge").style.opacity = 0; setTimeout(() => $("charge").remove(), 300);
  window.__carte = { descendre, remonter, pile: () => pile };
})();

/* Carte des feux : moteur de carte maison, sans tuiles ni fond externe.

   Une carte fixe (ni glisser ni molette), en projection conique conforme (Lambert-93 pour la
   France). Le cadrage, les mots et la forme des données viennent de F.carte (pays.py).
   On descend d'un niveau en cliquant une zone ou un point de feu : France > région >
   département > commune ; le fil en haut à gauche (ou un clic sur la mer) fait remonter.
   Les feux forment une grille régulière de points sur fond anthracite : chaque point résume
   les km² en feu de sa cellule, et la grille s'affine à chaque niveau jusqu'à la maille de
   1 km. Les contours (régions, départements, communes) sont des fichiers du site
   (donnees/explorer/fonds/), les feux les tuiles de l'exploration (donnees/explorer/mailles/).
   Projection et tracés : d3-geo, copié dans le site (d3-geo.min.js). */
(function () {
  "use strict";
  var scene = document.getElementById("carte-scene");
  if (!scene || !window.d3) return;
  var d3 = window.d3;
  var F = JSON.parse(document.getElementById("filtres-carte-donnees").textContent);
  var etiquettesPeriode = JSON.parse(document.getElementById("etiquettes-carte").textContent);
  var JOUR_ZERO = Date.parse(F.jour_zero + "T00:00:00Z");
  var MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];
  // Rampe des braises, du jaune au rouge sombre ; classes fixes de km² en feu par point.
  var RAMPE = ["#f7d35c", "#f4a53b", "#ec7030", "#d6452b", "#a3302c"];
  var BORNES = [2, 5, 15, 50];
  var CONTOUR = "#ecebe9";
  var ESPACE = 8; // écart entre deux points de la grille, en pixels à l'écran
  var C = F.carte;
  var MAILLE = 0.01; // maille de la grille des données : 0,01° (environ 1 km)
  var DUREE = 420; // animation d'un changement de niveau, en ms
  var NOM_NIVEAU = { pays: "Pays", region: C.niveaux.region[0], departement: C.niveaux.departement[0], commune: "Commune" };
  var NOM_ENFANTS = { region: C.niveaux.region[1], departement: C.niveaux.departement[1], commune: "Communes les plus touchées" };

  var $ = function (id) { return document.getElementById(id); };
  var svg = $("carte-svg"), monde = $("carte-monde"), calqueContexte = $("carte-contexte"), calqueZones = $("carte-zones");
  var canvas = $("carte-points"), ctx = canvas.getContext("2d"), bulle = $("carte-bulle"), noms = $("carte-noms");
  var choixPeriode = $("carte-periode"), choixSaison = $("carte-saison"), choixDep = $("carte-departement");
  var choixFeux = $("carte-feux"), choixAgricoles = $("carte-agricoles"), choixEcobuages = $("carte-ecobuages");
  var resume = $("carte-resume");
  var SVGNS = "http://www.w3.org/2000/svg";
  var reduit = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // --- Petits utilitaires ------------------------------------------------------------------
  function nombre(v) { return Math.round(v).toString().replace(/\B(?=(\d{3})+(?!\d))/g, " "); }
  function pluriel(n, mot) { return nombre(n) + " " + mot + (n > 1 ? "s" : ""); }
  function jourDate(j) { return new Date(JOUR_ZERO + j * 86400000); }
  function jourFr(j) {
    var d = jourDate(j);
    return (d.getUTCDate() === 1 ? "1er" : d.getUTCDate()) + " " + MOIS[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }
  function couleur(km2) { return RAMPE[BORNES.filter(function (b) { return km2 >= b; }).length]; }
  function echapper(t) { return String(t).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function json(url) {
    return fetch(url).then(function (r) { if (!r.ok) throw new Error(url + " : " + r.status); return r.json(); });
  }

  // --- Données -------------------------------------------------------------------------------
  var BASE = "donnees/explorer/";
  var fonds = Promise.all([json(BASE + "fonds/regions.json"), json(BASE + "fonds/departements.json")]);
  var tuiles = null, episodesAnnees = null, communesDe = {};
  // Un échec (réseau coupé un instant) n'est pas gardé : le prochain filtre réessaie.
  function oublierSiEchec(promesse, oublier) {
    promesse.catch(oublier);
    return promesse;
  }
  // C.parPeriode (Australie) : un seul fichier par période, au lieu de toutes les tuiles.
  var periodes = {};
  function chargerPeriode(chemin) {
    periodes[chemin] = periodes[chemin] || oublierSiEchec(json(BASE + chemin), function () { delete periodes[chemin]; });
    return periodes[chemin];
  }
  function chargerTuiles(annee) {
    if (C.parPeriode) return chargerPeriode("carte/" + (annee || "recent") + ".json").then(function (t) { return [t]; });
    tuiles = tuiles || oublierSiEchec(json(BASE + "mailles/index.json").then(function (noms) {
      return Promise.all(noms.map(function (n) { return json(BASE + "mailles/" + n + ".json"); }));
    }), function () { tuiles = null; });
    return tuiles;
  }
  function chargerEpisodes(annee) {
    if (C.parPeriode) return chargerPeriode("episodes/" + annee + "-tout.json");
    episodesAnnees = episodesAnnees || oublierSiEchec(json(BASE + "episodes.json"), function () { episodesAnnees = null; });
    return episodesAnnees;
  }
  function chargerCommunes(dep) {
    if (C.parPeriode) return Promise.resolve({ type: "FeatureCollection", features: [] });
    communesDe[dep] = communesDe[dep] || json(BASE + "fonds/communes/" + dep + ".json").catch(function () {
      return { type: "FeatureCollection", features: [] }; // contours absents : on reste au département
    });
    return communesDe[dep];
  }

  var maille = MAILLE; // côté des cases affichées, en degrés
  function km2(mailles) { return mailles.reduce(function (s, m) { return s + m.p; }, 0); }

  // Mailles-jours retenues par les filtres : position (centre de la maille), jour, taille du
  // feu (km² en feu de son épisode) et rang de l'épisode.
  function filtrer(ts, annee, saison, feux, agricoles, ecobuages) {
    var dernier = 0, res = [];
    maille = (ts[0] && ts[0].pas) || MAILLE;
    ts.forEach(function (t) { for (var k = 0; k < t.j.length; k++) if (t.j[k] > dernier) dernier = t.j[k]; });
    ts.forEach(function (t) {
      for (var k = 0; k < t.j.length; k++) {
        var grand = t.g ? t.g[k] === 1 : t.e[k] >= F.seuil;
        if (feux === "grands" && !grand) continue;
        if (!agricoles && t.a && t.a[k] === 1) continue;
        if (!ecobuages && t.a && t.a[k] === 2) continue;
        var d = jourDate(t.j[k]);
        if (annee === null ? t.j[k] <= dernier - F.jours_carte : d.getUTCFullYear() !== annee) continue;
        var m = d.getUTCMonth() + 1, ete = m >= 6 && m <= 10;
        if (saison === "ete" && !ete) continue;
        if (saison === "hors_ete" && ete) continue;
        if (t.pas) { // cases déjà centrées : p km² chacune, dans la zone d
          res.push({ lat: t.lat[k], lon: t.lon[k], j: t.j[k], e: t.e[k], ep: t.ep[k], p: t.p[k], d: t.d[k], g: grand });
          continue;
        }
        // + 1e-6 : 43.52 * 100 vaut 4351.999… en virgule flottante.
        res.push({
          lat: (Math.floor(t.lat[k] * 100 + 1e-6) + 0.5) * MAILLE,
          lon: (Math.floor(t.lon[k] * 100 + 1e-6) + 0.5) * MAILLE,
          j: t.j[k], e: t.e[k], ep: t.ep[k], p: 1, g: grand
        });
      }
    });
    return res;
  }

  // --- Projection fixe et vue ---------------------------------------------------------------
  var W = 0, H = 0, dpr = 1, proj = null, chemin = null, france = null;
  var vue = { k: 1, x: 0, y: 0 };
  function dimensionner() {
    W = scene.clientWidth; H = scene.clientHeight; dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    var haut = W < 600 ? 56 : 64;
    proj = d3.geoConicConformal().parallels(C.paralleles).rotate([-C.rotation, 0])
      .fitExtent([[16, haut], [W - 16, H - 40]], france);
    chemin = d3.geoPath(proj);
  }
  function cadrer(feature) {
    if (!feature) return { k: 1, x: 0, y: 0 };
    var b = chemin.bounds(feature), haut = W < 600 ? 56 : 64;
    var k = Math.min(160, 0.88 / Math.max((b[1][0] - b[0][0]) / W, (b[1][1] - b[0][1]) / (H - haut - 40)));
    return { k: k, x: W / 2 - k * (b[0][0] + b[1][0]) / 2, y: (H + haut - 40) / 2 - k * (b[0][1] + b[1][1]) / 2 };
  }
  function poserVue(v) {
    vue = v;
    monde.setAttribute("transform", "translate(" + v.x + "," + v.y + ") scale(" + v.k + ")");
  }

  // --- Niveaux -------------------------------------------------------------------------------
  // Un niveau : {type, code, nom, feature, mailles, enfants}. pile[0] est la France.
  var pile = [], regions = null, departements = null;
  function enfantsDe(n) {
    if (n.type === "pays") return Promise.resolve(regions.features.map(function (f) { return zone("region", f); }));
    if (n.type === "region") {
      return Promise.resolve(departements.features.filter(function (f) { return f.properties.region === n.code; })
        .map(function (f) { return zone("departement", f); }));
    }
    if (n.type === "departement") {
      return chargerCommunes(n.code).then(function (c) { return c.features.map(function (f) { return zone("commune", f); }); });
    }
    return Promise.resolve([]);
  }
  function zone(type, f) { return { type: type, code: String(f.id), nom: f.properties.nom, feature: f, mailles: [], enfants: [] }; }

  // Rattache chaque maille à l'une des zones : emprise d'abord, puis point dans le polygone.
  function repartir(zones, mailles) {
    if (C.parPeriode) { // la zone de chaque case est connue : pas de calcul géométrique
      var parCode = {}, regionDe = {};
      departements.features.forEach(function (f) { regionDe[f.id] = f.properties.region; });
      zones.forEach(function (z) { z.mailles = []; parCode[z.code] = z; });
      mailles.forEach(function (m) {
        var z = parCode[m.d] || parCode[regionDe[m.d]];
        if (z) z.mailles.push(m);
      });
      return;
    }
    var boites = zones.map(function (z) { return d3.geoBounds(z.feature); });
    zones.forEach(function (z) { z.mailles = []; });
    mailles.forEach(function (m) {
      for (var i = 0; i < zones.length; i++) {
        var b = boites[i];
        if (m.lon < b[0][0] || m.lon > b[1][0] || m.lat < b[0][1] || m.lat > b[1][1]) continue;
        if (d3.geoContains(zones[i].feature, [m.lon, m.lat])) { zones[i].mailles.push(m); return; }
      }
    });
  }
  function zoneDe(zones, lon, lat) {
    for (var i = 0; i < zones.length; i++) if (d3.geoContains(zones[i].feature, [lon, lat])) return zones[i];
    return null;
  }

  // --- Grille de points ----------------------------------------------------------------------
  // Cellules en pixels de projection : ESPACE pixels à l'écran au zoom du niveau, jamais plus
  // fines que la maille de 1 km (au niveau commune, un point par maille).
  var grille = [], pas = 1, pasEcran = ESPACE, motif = null, tracesZone = null;
  function construireGrille(n) {
    var pasMaille = Math.abs(proj([C.centre[0] + maille, C.centre[1]])[0] - proj(C.centre)[0]);
    pas = Math.max(ESPACE / vue.k, pasMaille);
    pasEcran = pas * vue.k;
    var cellules = {};
    n.mailles.forEach(function (m) {
      var p = proj([m.lon, m.lat]), i = Math.floor(p[0] / pas), j = Math.floor(p[1] / pas), cle = i + "_" + j;
      var c = cellules[cle] || (cellules[cle] = { px: (i + 0.5) * pas, py: (j + 0.5) * pas, km2: 0, jours: {}, mailles: [] });
      c.km2 += m.p; c.jours[m.j] = 1; c.mailles.push(m);
    });
    grille = Object.keys(cellules).map(function (k) { return cellules[k]; });
    // Points éteints du fond : un motif répété, découpé à la forme de la zone.
    tracesZone = new Path2D(chemin(n.feature || france));
    var cote = Math.max(4, Math.round(pasEcran));
    var tuile = document.createElement("canvas");
    tuile.width = tuile.height = Math.round(cote * dpr);
    var t = tuile.getContext("2d");
    t.scale(dpr, dpr);
    t.fillStyle = "#3b3e44";
    t.beginPath(); t.arc(cote / 2, cote / 2, Math.min(1.3, cote * 0.16), 0, 7); t.fill();
    motif = ctx.createPattern(tuile, "repeat");
  }
  function dessiner(alpha) {
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (alpha <= 0) return;
    ctx.globalAlpha = alpha;
    if (motif && tracesZone) {
      ctx.save();
      ctx.setTransform(dpr * vue.k, 0, 0, dpr * vue.k, dpr * vue.x, dpr * vue.y);
      ctx.clip(tracesZone);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      // Le motif est calé sur la grille des feux : un point éteint au centre de chaque cellule.
      var ox = ((vue.x % pasEcran) + pasEcran) % pasEcran, oy = ((vue.y % pasEcran) + pasEcran) % pasEcran;
      motif.setTransform(new DOMMatrix().translate(ox, oy).scale(pasEcran / Math.max(4, Math.round(pasEcran)) / dpr));
      ctx.fillStyle = motif;
      ctx.fillRect(0, 0, W, H);
      ctx.restore();
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    var gros = pasEcran > ESPACE * 1.5;
    grille.forEach(function (g) {
      var x = vue.x + vue.k * g.px, y = vue.y + vue.k * g.py;
      if (x < -20 || y < -20 || x > W + 20 || y > H + 20) return;
      var r = gros ? pasEcran * 0.38 : Math.min(ESPACE * 0.5, 2.6 + Math.sqrt(g.km2) * 0.5);
      var c = couleur(g.km2);
      ctx.fillStyle = c; ctx.shadowColor = c; ctx.shadowBlur = g.km2 >= 15 ? 8 : 3;
      ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill();
      // Le rouge sombre ressort peu sur le fond : un fin contour clair pour les plus forts.
      if (g.km2 >= BORNES[3]) { ctx.shadowBlur = 0; ctx.strokeStyle = CONTOUR; ctx.lineWidth = 1; ctx.stroke(); }
    });
    ctx.shadowBlur = 0; ctx.globalAlpha = 1;
  }
  function pointSousSouris(ev) {
    var r = scene.getBoundingClientRect();
    return pointSous(ev.clientX - r.left, ev.clientY - r.top);
  }
  function pointSous(x, y) {
    var meilleur = null, dmin = Math.max(ESPACE, pasEcran) * 0.7;
    grille.forEach(function (g) {
      var d = Math.hypot(vue.x + vue.k * g.px - x, vue.y + vue.k * g.py - y);
      if (d < dmin) { dmin = d; meilleur = g; }
    });
    return meilleur;
  }

  // --- Ensembles de grands feux : leurs noms posés sur la carte ------------------------------
  // « Aude, 5–7 août » (même format que nom_court_episode côté Python).
  function nomCourt(e) {
    var d = e.debut.split("-").map(Number), f = e.fin.split("-").map(Number), jours;
    if (e.debut === e.fin) jours = f[2] + " " + MOIS[f[1] - 1];
    else if (d[0] === f[0] && d[1] === f[1]) jours = d[2] + "\u2013" + f[2] + " " + MOIS[f[1] - 1];
    else jours = d[2] + " " + MOIS[d[1] - 1] + " \u2013 " + f[2] + " " + MOIS[f[1] - 1];
    return e.nom + ", " + jours;
  }
  var nommes = [], nomDeRang = {};
  function poserNoms(n) {
    noms.textContent = "";
    var max = { pays: 5, region: 6, departement: 8, commune: 3 }[n.type];
    var poses = [];
    nommes.filter(function (e) { return !n.feature || d3.geoContains(n.feature, [e.lon, e.lat]); })
      .slice(0, max).forEach(function (e) {
        var p = proj([e.lon, e.lat]), x = vue.x + vue.k * p[0], y = vue.y + vue.k * p[1];
        var b = document.createElement("button");
        b.type = "button"; b.className = "nom-feu"; b.textContent = e.nom;
        b.style.setProperty("--couleur-feu", e.couleur || RAMPE[2]);
        noms.appendChild(b);
        var l = b.offsetWidth, h = b.offsetHeight, gauche = Math.min(Math.max(4, x + 10), W - l - 4), haut = y - h / 2;
        var chevauche = poses.some(function (r) { return gauche < r.x + r.l && r.x < gauche + l && haut < r.y + r.h && r.y < haut + h; });
        if (chevauche || haut < 52 || haut > H - h - 30) { b.remove(); return; }
        poses.push({ x: gauche, y: haut, l: l, h: h });
        b.style.transform = "translate(" + gauche + "px," + haut + "px)";
        b.addEventListener("click", function () { allerVers(e.lon, e.lat, 1); });
      });
  }

  // --- Tracé des zones -----------------------------------------------------------------------
  function tracer(n) {
    calqueContexte.textContent = ""; calqueZones.textContent = "";
    // Contexte : les voisines de la zone, en retrait (cliquables : on passe chez la voisine).
    var parent = pile.length > 1 ? pile[pile.length - 2] : null;
    if (parent) parent.enfants.forEach(function (z) {
      if (z === n) return;
      var p = document.createElementNS(SVGNS, "path");
      p.setAttribute("d", chemin(z.feature)); p.setAttribute("class", "voisine");
      p.addEventListener("click", function () { voisine(z); });
      calqueContexte.appendChild(p);
    });
    // Au niveau département, les départements des autres régions sont aussi cliquables.
    if (n.type === "departement") departements.features.forEach(function (f) {
      if (f.properties.region === parent.code) return;
      var p = document.createElementNS(SVGNS, "path");
      p.setAttribute("d", chemin(f)); p.setAttribute("class", "voisine");
      p.addEventListener("click", function () { allerAuDepartement(String(f.id)); });
      calqueContexte.appendChild(p);
    });
    var zones = n.enfants.length ? n.enfants : [n];
    zones.forEach(function (z) {
      var p = document.createElementNS(SVGNS, "path");
      p.setAttribute("d", chemin(z.feature)); p.setAttribute("class", "zone" + (z === n ? " active" : ""));
      p.addEventListener("mousemove", function (ev) {
        if (pointSousSouris(ev)) return;
        montrerBulle(ev, "<b>" + echapper(z.nom) + "</b><br>" + nombre(km2(z.mailles)) + " km² en feu" +
          (z !== n ? "<br><span class='discret'>Cliquez pour zoomer</span>" : ""));
      });
      p.addEventListener("mouseleave", cacherBulle);
      if (z !== n) p.addEventListener("click", function (ev) { if (!pointSousSouris(ev)) descendre(z); });
      calqueZones.appendChild(p);
    });
  }
  function montrerBulle(ev, html) {
    var r = scene.getBoundingClientRect();
    bulle.innerHTML = html; bulle.hidden = false;
    var x = ev.clientX - r.left + 14, y = ev.clientY - r.top + 14;
    bulle.style.left = Math.max(4, Math.min(x, W - bulle.offsetWidth - 8)) + "px";
    bulle.style.top = Math.max(4, Math.min(y, H - bulle.offsetHeight - 8)) + "px";
  }
  function cacherBulle() { bulle.hidden = true; }

  // --- Panneau, fil et adresse ---------------------------------------------------------------
  function bouton(html, action) {
    var b = document.createElement("button");
    b.type = "button"; b.innerHTML = html; if (action) b.addEventListener("click", action); else b.disabled = true;
    return b;
  }
  function majPanneau(n) {
    $("carte-niveau").textContent = NOM_NIVEAU[n.type];
    $("carte-titre").textContent = n.nom;
    $("carte-km2").textContent = nombre(km2(n.mailles));
    var jours = {}; n.mailles.forEach(function (m) { jours[m.j] = 1; });
    $("carte-jours").textContent = nombre(Object.keys(jours).length);
    var liste = $("carte-liste"); liste.textContent = "";
    var titre = document.createElement("h3"); liste.appendChild(titre);
    if (!n.mailles.length) { titre.textContent = "Aucun feu sur cette période"; return; }
    if (!n.enfants.length) {
      titre.textContent = "Jours de feu";
      var parJour = {}; n.mailles.forEach(function (m) { parJour[m.j] = (parJour[m.j] || 0) + m.p; });
      Object.keys(parJour).map(Number).sort(function (a, b) { return b - a; }).slice(0, 12).forEach(function (j) {
        liste.appendChild(bouton("<span>" + jourFr(j) + "</span><em>" + nombre(parJour[j]) + " km²</em>", null));
      });
      return;
    }
    titre.textContent = NOM_ENFANTS[n.enfants[0].type];
    var tries = n.enfants.map(function (e) { return { z: e, km2: km2(e.mailles) }; })
      .filter(function (e) { return e.km2; }).sort(function (a, b) { return b.km2 - a.km2; }).slice(0, 10);
    var max = tries.length ? tries[0].km2 : 1;
    tries.forEach(function (e) {
      liste.appendChild(bouton("<span>" + echapper(e.z.nom) + "</span><em>" + nombre(e.km2) + " km²</em>" +
        "<i class='barre' style='width:" + Math.max(4, 80 * e.km2 / max) + "%'></i>", function () { descendre(e.z); }));
    });
  }
  function majFil() {
    var fil = $("carte-fil"); fil.textContent = "";
    pile.forEach(function (n, i) {
      var b = document.createElement("button");
      b.type = "button"; b.textContent = n.nom;
      if (i === pile.length - 1) b.setAttribute("aria-current", "location");
      else b.addEventListener("click", function () { remonter(i); });
      fil.appendChild(b);
    });
  }
  function adresse() {
    var p = [];
    if (choixFeux.value !== "grands") p.push("feux=" + choixFeux.value);
    if (choixAgricoles.checked) p.push("agricoles=1");
    if (choixEcobuages.checked) p.push("ecobuages=1");
    if (choixPeriode.value) p.push("annee=" + choixPeriode.value);
    if (choixPeriode.value && choixSaison.value !== "tout") p.push("saison=" + choixSaison.value);
    var dep = pile.filter(function (n) { return n.type === "departement"; })[0];
    var com = pile.filter(function (n) { return n.type === "commune"; })[0];
    if (dep) p.push("dep=" + dep.code);
    if (com) p.push("commune=" + com.code);
    history.replaceState(null, "", p.length ? "#" + p.join("&") : location.pathname + location.search);
    choixDep.value = dep ? dep.code : "";
  }

  // --- Changer de niveau ---------------------------------------------------------------------
  var occupe = false;
  function animer(cible) {
    if (reduit) { poserVue(cible); return Promise.resolve(); }
    return new Promise(function (fin) {
      var depart = vue, t0 = performance.now();
      function etape(t) {
        // Effet discret : glissement court qui ralentit à l'arrivée, points seulement atténués.
        var u = Math.min(1, (t - t0) / DUREE), e = 1 - Math.pow(1 - u, 3);
        poserVue({ k: depart.k * Math.pow(cible.k / depart.k, e), x: depart.x + (cible.x - depart.x) * e, y: depart.y + (cible.y - depart.y) * e });
        dessiner(1 - 0.6 * Math.sin(Math.PI * u));
        if (u < 1) requestAnimationFrame(etape); else fin();
      }
      requestAnimationFrame(etape);
    });
  }
  function afficher(n, anime) {
    occupe = true;
    cacherBulle(); noms.textContent = "";
    scene.setAttribute("aria-busy", "true");
    return preparer(n).then(function () {
      tracer(n); majFil(); majPanneau(n);
      var cible = cadrer(n.feature);
      return anime ? animer(cible) : poserVue(cible);
    }).then(function () {
      construireGrille(n); dessiner(1); poserNoms(n); adresse();
    }).finally(function () { occupe = false; scene.removeAttribute("aria-busy"); });
  }
  function descendre(z) {
    if (occupe || !z) return Promise.resolve();
    pile.push(z);
    return afficher(z, true);
  }
  // Passe à une zone du même niveau sans remonter au parent : un seul mouvement.
  function voisine(z) {
    if (occupe || pile.length < 2) return Promise.resolve();
    pile[pile.length - 1] = z;
    return afficher(z, true);
  }
  // Calcule les enfants d'un niveau et leurs feux, sans rien dessiner.
  function preparer(n) {
    return enfantsDe(n).then(function (enfants) { n.enfants = enfants; repartir(enfants, n.mailles); });
  }
  function remonter(i) {
    if (occupe || i < 0) return Promise.resolve();
    pile = pile.slice(0, i + 1);
    return afficher(pile[i], true);
  }
  // Descend vers un point, de `profondeur` niveaux au plus (sans animation entre les étapes).
  function allerVers(lon, lat, profondeur) {
    if (occupe) return Promise.resolve();
    function suivant(reste) {
      var n = pile[pile.length - 1], z = zoneDe(n.enfants, lon, lat);
      if (!z || !reste) return Promise.resolve();
      pile.push(z);
      return afficher(z, reste === 1).then(function () { return suivant(reste - 1); });
    }
    return suivant(profondeur);
  }
  function allerAuDepartement(code) {
    var f = departements.features.filter(function (d) { return String(d.id) === code; })[0];
    if (!f) return Promise.resolve();
    if (occupe) return Promise.resolve();
    var reg = pile[0].enfants.filter(function (z) { return z.code === f.properties.region; })[0];
    if (!reg) { pile = pile.slice(0, 1); return afficher(pile[0], true); }
    // La région est préparée sans être affichée : on glisse directement vers le département.
    return preparer(reg).then(function () {
      var dep = reg.enfants.filter(function (z) { return z.code === code; })[0];
      if (!dep) return null;
      pile = [pile[0], reg, dep];
      return afficher(dep, true);
    });
  }

  // --- Clics et survol sur les points --------------------------------------------------------
  svg.addEventListener("click", function (ev) {
    var g = pointSousSouris(ev), n = pile[pile.length - 1];
    if (g) {
      var m = g.mailles[0], z = n.enfants.length ? zoneDe(n.enfants, m.lon, m.lat) : null;
      if (z) { ev.stopPropagation(); descendre(z); }
      return;
    }
    // Clic sur la mer ou hors de la zone : on remonte d'un niveau.
    if (ev.target === svg && pile.length > 1) remonter(pile.length - 2);
  }, true);
  svg.addEventListener("mousemove", function (ev) {
    var g = pointSousSouris(ev);
    svg.style.cursor = g ? "pointer" : "";
    if (!g) { if (ev.target === svg) cacherBulle(); return; }
    var jours = Object.keys(g.jours).map(Number).sort(function (a, b) { return a - b; });
    var top = g.mailles.reduce(function (a, m) { return m.e > a.e ? m : a; });
    var ens = nomDeRang[top.ep];
    var periode = jours.length > 1 ? "du " + jourFr(jours[0]) + " au " + jourFr(jours[jours.length - 1]) : "le " + jourFr(jours[0]);
    montrerBulle(ev, "<b>" + nombre(g.km2) + " km² en feu</b> " + periode +
      "<br>" + (ens ? "Feu : " + echapper(ens.nom) : !top.g ? "Petit feu" : "Grand feu de " + nombre(top.e) + " km²") +
      (pile[pile.length - 1].enfants.length ? "<br><span class='discret'>Cliquez pour zoomer</span>" : ""));
  });
  svg.addEventListener("mouseleave", cacherBulle);

  // --- Période, filtres et premier affichage -------------------------------------------------
  function ecartes() {
    var e = [];
    if (!choixAgricoles.checked) e.push("brûlages agricoles");
    if (!choixEcobuages.checked && !C.parPeriode) e.push("écobuages");
    return e.length ? " (hors " + e.join(" et ") + ")" : "";
  }
  function appliquer() {
    var annee = choixPeriode.value ? Number(choixPeriode.value) : null;
    var saison = annee ? choixSaison.value : "tout";
    choixSaison.disabled = !annee;
    // Le tableau ne connaît que les derniers jours : il disparaît quand on choisit une année.
    $("section-episodes").classList.toggle("cache", !!annee || !etiquettesPeriode.length);
    if (C.parPeriode) { // les années passées n'ont que les grands feux
      choixFeux.disabled = !!annee;
      if (annee) choixFeux.value = "grands";
    }
    var feux = choixFeux.value;
    resume.textContent = "Chargement des feux…";
    return Promise.all([chargerTuiles(annee), annee ? chargerEpisodes(annee) : null]).then(function (res) {
      var mailles = filtrer(res[0], annee, saison, feux, choixAgricoles.checked, choixEcobuages.checked);
      var repli = "";
      // Aucun grand feu sur la période (un mois d'hiver) : on montre tous les feux probables.
      if (feux === "grands" && !mailles.length && !(C.parPeriode && annee)) {
        mailles = filtrer(res[0], annee, saison, "tous", choixAgricoles.checked, choixEcobuages.checked);
        choixFeux.value = feux = "tous";
        repli = "Aucun grand feu sur cette période : la carte montre tous les feux probables. ";
      }
      // episodes.json donne debut et fin ; les étiquettes de la page ont déjà leur nom court.
      nommes = (annee ? res[1][annee + "-" + saison] || [] : etiquettesPeriode).map(function (e) {
        return { g: e.g, rangs: e.rangs, nom: e.debut ? nomCourt(e) : e.nom, couleur: e.couleur, lat: e.lat, lon: e.lon };
      });
      nomDeRang = {}; nommes.forEach(function (e) { e.rangs.forEach(function (r) { nomDeRang[r] = e; }); });
      // On garde la zone affichée : on redescend le même chemin avec les nouveaux feux.
      var chemin = pile.slice(1).map(function (n) { return n.code; });
      pile = [{ type: "pays", code: "pays", nom: C.nom, feature: null, mailles: mailles, enfants: [] }];
      return afficher(pile[0], false).then(function () {
        pile[0].mailles = []; pile[0].enfants.forEach(function (z) { pile[0].mailles = pile[0].mailles.concat(z.mailles); });
        majPanneau(pile[0]); construireGrille(pile[0]); dessiner(1);
        resume.textContent = repli + nombre(km2(pile[0].mailles)) + " km² en feu" +
          (feux === "grands" ? " dans de grands feux" : "") + ecartes() +
          (annee ? " en " + annee : " ces " + F.jours_carte + " derniers jours") +
          (saison === "ete" ? " (été)" : saison === "hors_ete" ? " (hors été)" : "") + "." +
          (C.parPeriode && annee ? " Les années passées ne montrent que les grands feux." : "");
        return chemin.reduce(function (p, code) {
          return p.then(function () {
            var z = pile[pile.length - 1].enfants.filter(function (e) { return e.code === code; })[0];
            if (!z) return null;
            pile.push(z);
            return afficher(z, false);
          });
        }, Promise.resolve());
      });
    }).catch(function (e) {
      resume.textContent = "Les feux n'ont pas pu être chargés (" + e.message + "). " +
        "En local, servez le site avec « python -m http.server ».";
    });
  }

  [choixPeriode, choixSaison, choixFeux, choixAgricoles, choixEcobuages].forEach(function (c) {
    c.addEventListener("change", function () { appliquer().then(adresse); });
  });
  choixDep.addEventListener("change", function () {
    if (choixDep.value) allerAuDepartement(choixDep.value); else remonter(0);
  });
  $("filtres-carte").addEventListener("submit", function (e) { e.preventDefault(); });
  var table = $("table-episodes");
  if (table) table.addEventListener("click", function (ev) {
    var b = ev.target.closest(".lien-episode");
    if (!b) return;
    pile = pile.slice(0, 1);
    afficher(pile[0], false).then(function () { return allerVers(Number(b.dataset.lon), Number(b.dataset.lat), 2); });
    scene.scrollIntoView({ behavior: reduit ? "auto" : "smooth", block: "center" });
  });
  var attente = null;
  window.addEventListener("resize", function () {
    clearTimeout(attente);
    attente = setTimeout(function () {
      if (!pile.length || occupe) return;
      dimensionner(); afficher(pile[pile.length - 1], false);
    }, 200);
  });

  fonds.then(function (res) {
    regions = res[0]; departements = res[1];
    france = { type: "FeatureCollection", features: regions.features };
    dimensionner();
    var params = {};
    location.hash.replace(/^#/, "").split("&").forEach(function (p) { var kv = p.split("="); params[kv[0]] = decodeURIComponent(kv[1] || ""); });
    if (params.feux === "vegetation") params.feux = "tous"; // ancien lien
    if (params.feux && choixFeux.querySelector('option[value="' + params.feux + '"]')) choixFeux.value = params.feux;
    choixAgricoles.checked = params.agricoles === "1";
    choixEcobuages.checked = params.ecobuages === "1";
    if (params.annee && choixPeriode.querySelector('option[value="' + params.annee + '"]')) {
      choixPeriode.value = params.annee;
      if (params.saison && choixSaison.querySelector('option[value="' + params.saison + '"]')) choixSaison.value = params.saison;
    }
    return appliquer().then(function () {
      if (!params.dep) return null;
      return allerAuDepartement(params.dep).then(function () {
        var n = pile[pile.length - 1];
        var c = params.commune && n.enfants.filter(function (z) { return z.code === params.commune; })[0];
        return c ? descendre(c) : null;
      });
    });
  }).catch(function (e) {
    resume.textContent = "Les contours de la carte n'ont pas pu être chargés (" + e.message + ").";
  }).finally(function () { scene.classList.add("prete"); });

  // Légende.
  var libelles = ["1", "2–4", "5–14", "15–49", "50 et plus"];
  $("carte-echelle").innerHTML = "<span>km² en feu par point</span>" + RAMPE.map(function (c, i) {
    return "<span><i style='background:" + c + (i === RAMPE.length - 1 ? ";outline:1px solid " + CONTOUR : "") + "'></i>" + libelles[i] + "</span>";
  }).join("");
})();

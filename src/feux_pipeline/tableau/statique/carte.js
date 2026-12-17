/* Carte des feux : noms des ensembles de grands feux, filtre de période et zoom sur un département.

   Les noms sont posés en HTML au-dessus de la carte et recalés à chaque déplacement :
   MapLibre n'écrit du texte qu'avec des polices hébergées ailleurs.
   Les mailles en feu sont chargées depuis donnees/explorer/mailles/ et dessinées en grille :
   carrés d'environ 15 km vus de loin, mailles de 1 km colorées par épisode en zoomant.
   « Toutes les détections » remet la figure écrite dans la page (30 derniers jours). */
(function () {
  "use strict";
  var graphique = document.getElementById("carte-points");
  if (!graphique) return;
  var F = JSON.parse(document.getElementById("filtres-carte-donnees").textContent);
  var etiquettes = JSON.parse(document.getElementById("etiquettes-carte").textContent);
  var ESPACE = " ";
  var MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];
  var JOUR_ZERO = Date.parse(F.jour_zero + "T00:00:00Z");
  var choixPeriode = document.getElementById("carte-periode");
  var choixSaison = document.getElementById("carte-saison");
  var choixDep = document.getElementById("carte-departement");
  var choixFeux = document.getElementById("carte-feux");
  var choixAgricoles = document.getElementById("carte-agricoles");
  var choixEcobuages = document.getElementById("carte-ecobuages");
  var resume = document.getElementById("carte-resume");
  var aideAnnee = document.getElementById("carte-aide-annee");
  var origine = null, resumeOrigine = resume.textContent, tableOrigine = null, etiquettesOrigine = etiquettes;
  var toutesLesTuiles = null;

  function nombre(v, dec) {
    var t = Number(v).toFixed(dec || 0).split(".");
    t[0] = t[0].replace(/\B(?=(\d{3})+(?!\d))/g, ESPACE);
    return t.join(",");
  }
  function dateFr(iso) {
    var d = new Date(iso + "T00:00:00Z");
    return (d.getUTCDate() === 1 ? "1er" : d.getUTCDate()) + " " + MOIS[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }
  function nomCourt(e) {
    var d = new Date(e.debut + "T00:00:00Z"), f = new Date(e.fin + "T00:00:00Z");
    var jours = e.debut === e.fin ? f.getUTCDate() + " " + MOIS[f.getUTCMonth()]
      : d.getUTCMonth() === f.getUTCMonth() ? d.getUTCDate() + "–" + f.getUTCDate() + " " + MOIS[f.getUTCMonth()]
      : d.getUTCDate() + " " + MOIS[d.getUTCMonth()] + " – " + f.getUTCDate() + " " + MOIS[f.getUTCMonth()];
    return e.nom + ", " + jours;
  }

  // --- Noms des épisodes -------------------------------------------------------------------
  var calque = document.createElement("div");
  calque.className = "etiquettes-carte";
  calque.setAttribute("aria-hidden", "true"); // le tableau sous la carte donne les mêmes noms
  var divs = [];
  function poserEtiquettes(liste) {
    etiquettes = liste;
    calque.innerHTML = "";
    divs = liste.map(function (e, i) {
      var d = document.createElement("div");
      // Au-delà des 4 plus grands : nom plus petit, montré seulement s'il a sa place.
      d.className = "etiquette-episode" + (i >= 4 ? " secondaire" : "");
      d.textContent = e.nom;
      d.style.setProperty("--couleur-episode", e.couleur);
      calque.appendChild(d);
      return d;
    });
    placer();
  }
  function placer() {
    var sous = graphique._fullLayout && graphique._fullLayout.map && graphique._fullLayout.map._subplot;
    if (!sous || !sous.map) return;
    var carte = sous.map, cadre = carte.getContainer();
    if (calque.parentNode !== cadre) cadre.appendChild(calque);
    // Du plus grand au plus petit épisode : chaque nom essaie quatre places autour de son
    // point (à droite puis à gauche, au-dessus puis en dessous) et prend la première libre,
    // sans sortir du cadre. Faute de place, il descend d'une ligne à la fois.
    var poses = [], largeur = cadre.clientWidth;
    function libre(x, y, l, h) {
      return !poses.some(function (r) { return x < r.x + r.l && r.x < x + l && y < r.y + r.h && r.y < y + h; });
    }
    var hauteur = cadre.clientHeight;
    etiquettes.forEach(function (e, i) {
      var p = carte.project([e.lon, e.lat]);
      // Épisode hors du cadre (après un zoom) : pas de nom collé au bord.
      divs[i].hidden = p.x < 0 || p.x > largeur || p.y < 0 || p.y > hauteur;
      if (divs[i].hidden) return;
      var l = divs[i].offsetWidth, h = divs[i].offsetHeight;
      var places = [[p.x + 10, p.y - h - 6], [p.x - 10 - l, p.y - h - 6], [p.x + 10, p.y + 6], [p.x - 10 - l, p.y + 6]]
        .filter(function (c) { return c[0] >= 4 && c[0] + l <= largeur - 4; });
      if (!places.length) places = [[Math.max(4, Math.min(p.x - l / 2, largeur - l - 4)), p.y - h - 6]];
      var choix = places.find(function (c) { return libre(c[0], c[1], l, h); });
      if (!choix && i >= 4) { divs[i].hidden = true; return; }
      var x = (choix || places[0])[0], y = (choix || places[0])[1];
      for (var essai = 0; !choix && essai < 8 && !libre(x, y, l, h); essai++) y += h + 2;
      poses.push({ x: x, y: y, l: l, h: h });
      divs[i].style.transform = "translate(" + x + "px," + y + "px)";
    });
    if (!carte._etiquettesBranchees) {
      carte.on("move", placer);
      carte.on("resize", placer);
      carte._etiquettesBranchees = true;
    }
  }

  // --- Mise en page mobile -----------------------------------------------------------------
  // Sur un écran étroit, la légende passe sous la carte au lieu de la recouvrir.
  if (window.matchMedia("(max-width: 600px)").matches) {
    Plotly.relayout(graphique, {
      "legend.orientation": "h", "legend.x": 0, "legend.xanchor": "left",
      "legend.y": 0, "legend.yanchor": "top", "margin.b": 110, "height": 620
    });
  }

  // --- Période ---------------------------------------------------------------------------
  function chargerTuiles() {
    if (!toutesLesTuiles) {
      toutesLesTuiles = fetch("donnees/explorer/mailles/index.json")
        .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
        .then(function (noms) {
          return Promise.all(noms.map(function (n) {
            return fetch("donnees/explorer/mailles/" + n + ".json").then(function (r) { return r.json(); });
          }));
        });
    }
    return toutesLesTuiles;
  }
  var episodes = null;
  function chargerEpisodes() {
    episodes = episodes || fetch("donnees/explorer/episodes.json").then(function (r) { return r.json(); });
    return episodes;
  }

  // --- Grille des mailles-jours en feu --------------------------------------------------------
  // Vue de loin : carrés de G.pas degrés colorés selon le nombre de mailles-jours en feu.
  // À partir du zoom G.zoom_fin : chaque maille de 0,01°, colorée selon son épisode (les
  // épisodes nommés gardent leur couleur, les autres en orange clair).
  var G = F.grille;
  function carre(lat0, lon0, cote, marge) {
    var a = lon0 + marge, b = lat0 + marge, c = lon0 + cote - marge, d = lat0 + cote - marge;
    return { type: "Feature", properties: {}, geometry: { type: "Polygon", coordinates: [[[a, b], [c, b], [c, d], [a, d], [a, b]]] } };
  }
  function couche(features, couleur, fine) {
    var c = { sourcetype: "geojson", source: { type: "FeatureCollection", features: features }, type: "fill", color: couleur, opacity: 0.95 };
    if (fine) c.minzoom = G.zoom_fin; else c.maxzoom = G.zoom_fin;
    return c;
  }
  function pluriel(n, mot) { return nombre(n) + " " + mot + (n > 1 ? "s" : ""); }
  function jourFr(j) {
    var d = new Date(JOUR_ZERO + j * 86400000);
    return (d.getUTCDate() === 1 ? "1er" : d.getUTCDate()) + " " + MOIS[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }
  // Sous le seuil, le chiffre (souvent 1 km², la taille du pixel) tromperait : on dit « petit feu ».
  function tailleFeu(e) { return e < F.seuil ? "petit feu (moins de " + F.seuil + " km²)" : "grand feu · " + nombre(e) + " km² en feu"; }
  function libelleEpisode(m, noms) {
    var e = noms[m.ep];
    return e ? "<b>" + e.nom + "</b>" + (e.nb > 1 ? " (ensemble de " + e.nb + " feux)" : "") : tailleFeu(m.e) + ", vu le " + jourFr(m.j);
  }
  function plusGrand(acc, t, k) {
    if (!acc.top || t.e[k] > acc.top.e) acc.top = { e: t.e[k], ep: t.ep[k], j: t.j[k] };
  }

  // annee = null : les F.jours_carte derniers jours. feux : grands ou tous. agricoles,
  // ecobuages : false pour écarter les brûlages agricoles (t.a = 1) et les écobuages (t.a = 2),
  // choix par défaut.
  // nommes : ensembles de feux nommés sur la carte ({g, rangs, nom, couleur, nb}) ; les
  // mailles d'un épisode (t.ep, son rang) prennent la couleur de son ensemble.
  function figureGrille(tuiles, annee, saison, feux, agricoles, ecobuages, nommes) {
    
    var gros = {}, fins = {}, nbMj = 0, n = 0, dernier = 0;
    var noms = {};
    nommes.forEach(function (e) { e.rangs.forEach(function (r) { noms[r] = e; }); });
    tuiles.forEach(function (t) { for (var k = 0; k < t.j.length; k++) if (t.j[k] > dernier) dernier = t.j[k]; });
    tuiles.forEach(function (t) {
      for (var k = 0; k < t.j.length; k++) {
        if (feux === "grands" && t.e[k] < F.seuil) continue;
        if (!agricoles && t.a[k] === 1) continue;
        if (!ecobuages && t.a[k] === 2) continue;
        var d = new Date(JOUR_ZERO + t.j[k] * 86400000);
        if (annee === null ? t.j[k] <= dernier - F.jours_carte : d.getUTCFullYear() !== annee) continue;
        var m = d.getUTCMonth() + 1, ete = m >= 6 && m <= 10;
        if (saison === "ete" && !ete) continue;
        if (saison === "hors_ete" && ete) continue;
        nbMj++; n += t.n[k];
        var gi = Math.floor(t.lat[k] / G.pas), gj = Math.floor(t.lon[k] / G.pas), cg = gi + "_" + gj;
        var g = gros[cg] || (gros[cg] = { i: gi, j: gj, mj: 0, jours: {} });
        g.mj++; g.jours[t.j[k]] = 1; plusGrand(g, t, k);
        // + 1e-6 : 43.52 * 100 vaut 4351.999… en virgule flottante.
        var fi = Math.floor(t.lat[k] * 100 + 1e-6), fj = Math.floor(t.lon[k] * 100 + 1e-6), cf = fi + "_" + fj;
        var f = fins[cf] || (fins[cf] = { i: fi, j: fj, mj: 0, frp: 0, dernier: 0 });
        f.mj++; f.frp += t.frp[k] || 0; if (t.j[k] > f.dernier) f.dernier = t.j[k]; plusGrand(f, t, k);
      }
    });

    var couches = [], traces = [];
    // Carrés de la vue d'ensemble, une couche par classe.
    var classes = G.couleurs.map(function () { return []; });
    var gLat = [], gLon = [], gTexte = [];
    Object.keys(gros).forEach(function (c) {
      var g = gros[c], classe = G.bornes.filter(function (b) { return g.mj >= b; }).length;
      classes[classe].push(carre(g.i * G.pas, g.j * G.pas, G.pas, G.pas * 0.03));
      gLat.push((g.i + 0.5) * G.pas); gLon.push((g.j + 0.5) * G.pas);
      gTexte.push("<b>" + nombre(g.mj) + " km² en feu</b> (cumulés)<br>sur " + pluriel(Object.keys(g.jours).length, "jour") +
        "<br>Plus grand feu : " + libelleEpisode(g.top, noms) + "<br><i>Cliquez pour zoomer</i>");
    });
    classes.forEach(function (f, i) { if (f.length) couches.push(couche(f, G.couleurs[i], false)); });
    // Mailles de 1 km : une couche par ensemble nommé, une pour les autres.
    var parEpisode = {}, autres = [], fLat = [], fLon = [], fTexte = [];
    Object.keys(fins).forEach(function (c) {
      var f = fins[c], carreF = carre(f.i / 100, f.j / 100, 0.01, 0);
      var ens = noms[f.top.ep];
      if (ens) (parEpisode[ens.g] = parEpisode[ens.g] || []).push(carreF); else autres.push(carreF);
      fLat.push((f.i + 0.5) / 100); fLon.push((f.j + 0.5) / 100);
      fTexte.push("<b>Carré de 1 km²</b><br>En feu " + pluriel(f.mj, "jour") + ", dernier le " + jourFr(f.dernier) +
        (f.frp ? "<br>" + nombre(f.frp, 1) + " MW cumulés" : "") + "<br>Feu : " + libelleEpisode(f.top, noms));
    });
    if (autres.length) couches.push(couche(autres, G.autres, true));
    nommes.forEach(function (e) { if (parEpisode[e.g]) couches.push(couche(parEpisode[e.g], e.couleur, true)); });

    // Survol : marqueurs transparents au centre des carrés (ceux de la vue en cours seulement).
    var fin = graphique.layout.map.zoom >= G.zoom_fin;
    traces.push({ type: "scattermap", lat: gLat, lon: gLon, mode: "markers", meta: "gros", visible: !fin, showlegend: false,
      marker: { size: 16, opacity: 0 }, text: gTexte, hovertemplate: "%{text}<extra></extra>" });
    traces.push({ type: "scattermap", lat: fLat, lon: fLon, mode: "markers", meta: "fin", visible: fin, showlegend: false,
      marker: { size: 8, opacity: 0 }, text: fTexte, hovertemplate: "%{text}<extra></extra>" });
    // Légende : classes des carrés. Les ensembles de feux, trop nombreux et de couleurs
    // répétées, sont nommés sur la carte et dans le tableau.
    G.couleurs.forEach(function (c, i) {
      var bas = i === 0 ? 1 : G.bornes[i - 1], haut = i < G.bornes.length ? G.bornes[i] - 1 : null;
      traces.push({ type: "scattermap", lat: [null], lon: [null], mode: "markers", marker: { size: 12, color: c },
        name: haut === null ? bas + " et plus" : bas === haut ? String(bas) : bas + "–" + haut,
        legendgroup: "classes", legendgrouptitle: { text: "km² en feu par carré de 15 km" }, hoverinfo: "skip" });
    });
    return { traces: traces, couches: couches, nbMailles: nbMj, nbDetections: n, dessines: parEpisode };
  }

  // Passage d'une vue à l'autre : seuls les marqueurs de survol de la vue affichée restent actifs.
  var vueFine = null;
  function basculerSurvol() {
    var fin = graphique.layout.map.zoom >= G.zoom_fin;
    if (fin === vueFine) return;
    vueFine = fin;
    var gros = [], fins = [];
    graphique.data.forEach(function (t, i) { if (t.meta === "gros") gros.push(i); if (t.meta === "fin") fins.push(i); });
    if (gros.length) Plotly.restyle(graphique, { visible: !fin }, gros);
    if (fins.length) Plotly.restyle(graphique, { visible: fin }, fins);
  }
  function allerA(lat, lon, zoom) {
    Plotly.relayout(graphique, { "map.center": { lat: lat, lon: lon }, "map.zoom": zoom }).then(basculerSurvol);
  }

  function majTableEpisodes(liste) {
    var section = document.getElementById("section-episodes");
    var tbody = document.querySelector("#table-episodes tbody");
    if (tableOrigine === null) tableOrigine = tbody.innerHTML;
    if (liste === null) { tbody.innerHTML = tableOrigine; section.classList.toggle("cache", !etiquettesOrigine.length); return; }
    tbody.innerHTML = "";
    liste.forEach(function (e) {
      var tr = document.createElement("tr");
      var nom = document.createElement("td"), bouton = document.createElement("button"), pastille = document.createElement("span");
      bouton.type = "button"; bouton.className = "lien-episode"; bouton.dataset.lat = e.lat; bouton.dataset.lon = e.lon;
      pastille.className = "pastille"; pastille.style.color = e.couleur; pastille.setAttribute("aria-hidden", "true");
      bouton.appendChild(pastille); bouton.appendChild(document.createTextNode(nomCourt(e)));
      nom.appendChild(bouton);
      tr.appendChild(nom);
      [dateFr(e.debut), dateFr(e.fin), [nombre(e.nb)], [nombre(e.mj)], [nombre(e.n)]].forEach(function (v) {
        var td = document.createElement("td");
        if (Array.isArray(v)) { td.className = "nombre"; v = v[0]; }
        td.textContent = v; tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    section.classList.toggle("cache", !liste.length);
  }

  function ecartes(agricoles, ecobuages) {
    if (agricoles && ecobuages) return "";
    if (agricoles) return " hors écobuages";
    if (ecobuages) return " hors brûlages agricoles";
    return " hors écobuages et brûlages agricoles";
  }

  function appliquerPeriode() {
    var annee = choixPeriode.value ? Number(choixPeriode.value) : null;
    var saison = annee ? choixSaison.value : "tout";
    var feux = choixFeux.value, agricoles = choixAgricoles.checked, ecobuages = choixEcobuages.checked;
    choixSaison.disabled = !annee;
    // La figure « Toutes les détections » est écrite dans la page : le filtre ne s'y applique pas.
    choixAgricoles.disabled = choixEcobuages.disabled = feux === "detections";
    // « Toutes les détections » est la figure écrite dans la page : 30 derniers jours seulement.
    choixFeux.querySelector('option[value="detections"]').disabled = !!annee;
    if (annee && feux === "detections") { choixFeux.value = feux = "grands"; }
    if (!origine) origine = { data: graphique.data, layout: JSON.parse(JSON.stringify(graphique.layout)) };
    var vue = { center: graphique.layout.map.center, zoom: graphique.layout.map.zoom };
    if (feux === "detections") {
      Plotly.react(graphique, origine.data, Object.assign({}, origine.layout, { map: Object.assign({}, origine.layout.map, vue) }));
      resume.textContent = resumeOrigine;
      aideAnnee.classList.add("cache");
      poserEtiquettes(etiquettesOrigine);
      majTableEpisodes(null);
      return;
    }
    var periode = annee ? String(annee) : "des " + F.jours_carte + " derniers jours";
    resume.textContent = "Chargement des feux " + (annee ? "de " + annee : periode) + "…";
    Promise.all([chargerTuiles(), chargerEpisodes()]).then(function (res) {
      var eps = annee ? res[1][annee + "-" + saison] || [] : null;
      var nommes = annee
        ? eps.map(function (e) { return { g: e.g, rangs: e.rangs, nom: nomCourt(e), couleur: e.couleur, nb: e.nb, lat: e.lat, lon: e.lon }; })
        : etiquettesOrigine;
      var f = figureGrille(res[0], annee, saison, feux, agricoles, ecobuages, nommes);
      var repli = "";
      // Pas un seul grand feu sur la période (un mois d'hiver, par exemple) : plutôt qu'une
      // carte vide, on montre tous les feux probables et on le dit.
      if (feux === "grands" && f.nbMailles === 0) {
        f = figureGrille(res[0], annee, saison, "tous", agricoles, ecobuages, nommes);
        choixFeux.value = feux = "tous";
        repli = "Aucun grand feu sur cette période : la carte montre tous les feux probables. ";
      }
      var layout = JSON.parse(JSON.stringify(origine.layout));
      layout.map.layers = (layout.map.layers || []).slice(0, 1).concat(f.couches); // contours + grille
      Object.assign(layout.map, vue);
      vueFine = null;
      Plotly.react(graphique, f.traces, layout);
      basculerSurvol();
      resume.textContent = repli + nombre(f.nbMailles) + " km² en feu" +
        (feux === "grands" ? " dans de grands feux" : "") + ecartes(agricoles, ecobuages) +
        (annee ? " en " + annee : " ces " + F.jours_carte + " derniers jours") +
        (saison === "ete" ? " (été)" : saison === "hors_ete" ? " (hors été)" : "") + ", " + nombre(f.nbDetections) + " détections de feux probables.";
      aideAnnee.classList.remove("cache");
      if (annee) {
        // Un ensemble absent de la carte (brûlage agricole ou écobuage écarté) perd son nom.
        poserEtiquettes(nommes.filter(function (e) { return f.dessines[e.g]; }));
        majTableEpisodes(eps.filter(function (e) { return f.dessines[e.g]; }));

      } else {
        poserEtiquettes(etiquettesOrigine.filter(function (e) { return f.dessines[e.g]; }));
        majTableEpisodes(null);
      }
    }).catch(function (e) {
      resume.textContent = "Les feux n'ont pas pu être chargés (" + e.message + "). " +
        "En local, servez le site avec « python -m http.server ». Choisissez « Toutes les détections » pour la carte des 30 derniers jours.";
    });
  }

  // --- Fond de carte -------------------------------------------------------------------------
  // En passant du plan au satellite (ou l'inverse), Plotly perd les couches posées sur le fond
  // (contours, grille, pixels) : MapLibre garde au mieux les calques sans leurs données. Une
  // fois la carte au repos, si aucune couche n'a plus ses données, on les vide puis on les
  // redonne, ce qui force Plotly à les recréer.
  var reposeEnCours = false;
  function reposerCouches(carteMl) {
    var couches = graphique.layout.map.layers || [];
    if (reposeEnCours || !couches.length) return;
    var intactes = carteMl.getStyle().layers.some(function (l) {
      return l.id.indexOf("plotly-layout-layer") === 0 && carteMl.getSource(l.source);
    });
    if (intactes) return;
    reposeEnCours = true;
    Plotly.relayout(graphique, { "map.layers": [] })
      .then(function () { return Plotly.relayout(graphique, { "map.layers": couches }); })
      .then(function () { reposeEnCours = false; }, function () { reposeEnCours = false; });
  }

  // --- Département -------------------------------------------------------------------------
  function zoomer() {
    var b = choixDep.value ? F.emprises[choixDep.value] : null;
    var cadre = graphique.getBoundingClientRect();
    if (!b) { Plotly.relayout(graphique, { "map.center": { lat: 46.6, lon: 2.4 }, "map.zoom": 4.6 }); return; }
    var lat = (b[1] + b[3]) / 2, lon = (b[0] + b[2]) / 2;
    // Zoom pour que le département remplisse la carte (tuiles de 512 px chez MapLibre).
    var zx = Math.log2((cadre.width * 0.85 * 360) / (512 * (b[2] - b[0])));
    var zy = Math.log2((cadre.height * 0.85 * 360) / (512 * (b[3] - b[1]) / Math.cos(lat * Math.PI / 180)));
    Plotly.relayout(graphique, { "map.center": { lat: lat, lon: lon }, "map.zoom": Math.min(zx, zy) });
  }

  function adresse() {
    var p = [];
    if (choixFeux.value !== "grands") p.push("feux=" + choixFeux.value);
    if (choixAgricoles.checked) p.push("agricoles=1");
    if (choixEcobuages.checked) p.push("ecobuages=1");
    if (choixPeriode.value) p.push("annee=" + choixPeriode.value);
    if (choixPeriode.value && choixSaison.value !== "tout") p.push("saison=" + choixSaison.value);
    if (choixDep.value) p.push("dep=" + choixDep.value);
    history.replaceState(null, "", p.length ? "#" + p.join("&") : location.pathname + location.search);
  }

  document.getElementById("filtres-carte").addEventListener("submit", function (e) { e.preventDefault(); });
  choixPeriode.addEventListener("change", function () { appliquerPeriode(); adresse(); });
  choixSaison.addEventListener("change", function () { appliquerPeriode(); adresse(); });
  choixFeux.addEventListener("change", function () { appliquerPeriode(); adresse(); });
  choixAgricoles.addEventListener("change", function () { appliquerPeriode(); adresse(); });
  choixEcobuages.addEventListener("change", function () { appliquerPeriode(); adresse(); });
  choixDep.addEventListener("change", function () { zoomer(); adresse(); });
  graphique.on("plotly_afterplot", placer);
  graphique.on("plotly_relayout", basculerSurvol);
  graphique.on("plotly_click", function (ev) {
    var p = ev.points && ev.points[0];
    if (p && p.data.meta === "gros") allerA(p.lat, p.lon, G.zoom_fin + 1.5);
  });
  document.getElementById("table-episodes").addEventListener("click", function (ev) {
    var b = ev.target.closest(".lien-episode");
    if (!b) return;
    allerA(Number(b.dataset.lat), Number(b.dataset.lon), 11);
    graphique.scrollIntoView({ behavior: "smooth", block: "center" });
  });

  window.addEventListener("load", function () {
    poserEtiquettes(etiquettes);
    var params = {};
    location.hash.replace(/^#/, "").split("&").forEach(function (p) { var kv = p.split("="); params[kv[0]] = kv[1]; });
    if (params.dep && F.emprises[params.dep]) { choixDep.value = params.dep; zoomer(); }
    if (params.feux === "vegetation") params.feux = "tous"; // ancien lien : hors brûlages agricoles
    if (params.feux && choixFeux.querySelector('option[value="' + params.feux + '"]')) choixFeux.value = params.feux;
    choixAgricoles.checked = params.agricoles === "1";
    choixEcobuages.checked = params.ecobuages === "1";
    if (params.annee && choixPeriode.querySelector('option[value="' + params.annee + '"]')) {
      choixPeriode.value = params.annee;
      if (params.saison && choixSaison.querySelector('option[value="' + params.saison + '"]')) choixSaison.value = params.saison;
    }
    // Redessiner avant que la carte ait fini son premier rendu laisse l'ancienne figure à
    // l'écran (Plotly ignore la mise à jour) : on attend que MapLibre soit au repos.
    var sous = graphique._fullLayout.map && graphique._fullLayout.map._subplot;
    if (sous && sous.map) sous.map.on("idle", function () { reposerCouches(sous.map); });
    if (sous && sous.map && !sous.map.loaded()) sous.map.once("idle", appliquerPeriode);
    else appliquerPeriode(); // par défaut : les grands feux des 30 derniers jours
  });
})();

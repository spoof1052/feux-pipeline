/* Carte des feux : noms des grands épisodes, filtre de période et zoom sur un département.

   Les noms sont posés en HTML au-dessus de la carte et recalés à chaque déplacement :
   MapLibre n'écrit du texte qu'avec des polices hébergées ailleurs.
   Par défaut, la carte montre les 30 derniers jours (figure écrite dans la page). Pour une
   année passée, les mailles en feu sont chargées depuis donnees/explorer/mailles/ et la
   figure est redessinée ; « 30 derniers jours » remet la figure d'origine. */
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
    divs = liste.map(function (e) {
      var d = document.createElement("div");
      d.className = "etiquette-episode";
      d.textContent = e.nom;
      d.style.setProperty("--lueur", e.couleur);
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
    etiquettes.forEach(function (e, i) {
      var p = carte.project([e.lon, e.lat]);
      var l = divs[i].offsetWidth, h = divs[i].offsetHeight;
      var places = [[p.x + 10, p.y - h - 6], [p.x - 10 - l, p.y - h - 6], [p.x + 10, p.y + 6], [p.x - 10 - l, p.y + 6]]
        .filter(function (c) { return c[0] >= 4 && c[0] + l <= largeur - 4; });
      if (!places.length) places = [[Math.max(4, Math.min(p.x - l / 2, largeur - l - 4)), p.y - h - 6]];
      var choix = places.find(function (c) { return libre(c[0], c[1], l, h); });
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

  // annee = null : les F.jours_carte derniers jours. grands : épisodes d'au moins F.seuil.
  function figureAnnee(tuiles, annee, saison, grands) {
    var lat = [], lon = [], texte = [], n = 0, dernier = 0;
    tuiles.forEach(function (t) { for (var k = 0; k < t.j.length; k++) if (t.j[k] > dernier) dernier = t.j[k]; });
    tuiles.forEach(function (t) {
      for (var k = 0; k < t.j.length; k++) {
        if (grands && t.e[k] < F.seuil) continue;
        var d = new Date(JOUR_ZERO + t.j[k] * 86400000);
        if (annee === null ? t.j[k] <= dernier - F.jours_carte : d.getUTCFullYear() !== annee) continue;
        var m = d.getUTCMonth() + 1, ete = m >= 6 && m <= 10;
        if (saison === "ete" && !ete) continue;
        if (saison === "hors_ete" && ete) continue;
        lat.push(t.lat[k]); lon.push(t.lon[k]); n += t.n[k];
        texte.push("<b>Maille en feu</b><br>" + (d.getUTCDate() === 1 ? "1er" : d.getUTCDate()) + " " + MOIS[d.getUTCMonth()] + " " + d.getUTCFullYear() +
          "<br>" + t.n[k] + " détection(s)" + (t.frp[k] !== null ? ", " + nombre(t.frp[k], 1) + " MW" : "") +
          "<br>Épisode de " + t.e[k] + " maille(s)-jour(s)");
      }
    });
    var orange = F.couleurs[0];
    var traces = [[26, 0.1], [13, 0.25]].map(function (h) {
      return { type: "scattermap", lat: lat, lon: lon, mode: "markers", marker: { size: h[0], color: orange, opacity: h[1] },
        hoverinfo: "skip", showlegend: false };
    });
    traces.push({ type: "scattermap", lat: lat, lon: lon, mode: "markers", name: grands ? "Grands feux" : "Feux probables", marker: { size: 6, color: "#ffd08a" },
      text: texte, hovertemplate: "%{text}<extra></extra>" });
    return { traces: traces, nbMailles: lat.length, nbDetections: n };
  }

  function majTableEpisodes(liste) {
    var section = document.getElementById("section-episodes");
    var tbody = document.querySelector("#table-episodes tbody");
    if (tableOrigine === null) tableOrigine = tbody.innerHTML;
    if (liste === null) { tbody.innerHTML = tableOrigine; section.classList.toggle("cache", !etiquettesOrigine.length); return; }
    tbody.innerHTML = "";
    liste.forEach(function (e, i) {
      var tr = document.createElement("tr");
      var nom = document.createElement("td"), pastille = document.createElement("span");
      pastille.className = "pastille"; pastille.style.color = F.couleurs[i]; pastille.setAttribute("aria-hidden", "true");
      nom.appendChild(pastille); nom.appendChild(document.createTextNode(nomCourt(e)));
      tr.appendChild(nom);
      [dateFr(e.debut), dateFr(e.fin), [nombre(e.mj)], [nombre(e.m)], [nombre(e.n)]].forEach(function (v) {
        var td = document.createElement("td");
        if (Array.isArray(v)) { td.className = "nombre"; v = v[0]; }
        td.textContent = v; tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    section.classList.toggle("cache", !liste.length);
  }

  function appliquerPeriode() {
    var annee = choixPeriode.value ? Number(choixPeriode.value) : null;
    var saison = annee ? choixSaison.value : "tout";
    var feux = choixFeux.value;
    choixSaison.disabled = !annee;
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
    resume.textContent = "Chargement des mailles en feu " + (annee ? "de " + annee : periode) + "…";
    Promise.all([chargerTuiles(), chargerEpisodes()]).then(function (res) {
      var f = figureAnnee(res[0], annee, saison, feux === "grands");
      var repli = "";
      // Pas un seul grand feu sur la période (un mois d'hiver, par exemple) : plutôt qu'une
      // carte vide, on montre tous les feux probables et on le dit.
      if (feux === "grands" && f.nbMailles === 0) {
        f = figureAnnee(res[0], annee, saison, false);
        choixFeux.value = feux = "tous";
        repli = "Aucun grand feu sur cette période : la carte montre tous les feux probables. ";
      }
      var layout = JSON.parse(JSON.stringify(origine.layout));
      layout.map.layers = (layout.map.layers || []).slice(0, 1); // garde les contours
      Object.assign(layout.map, vue);
      Plotly.react(graphique, f.traces, layout);
      resume.textContent = repli + nombre(f.nbMailles) + " mailles-jours en feu" + (feux === "grands" ? " dans de grands feux" : "") +
        (annee ? " en " + annee : " ces " + F.jours_carte + " derniers jours") +
        (saison === "ete" ? " (été)" : saison === "hors_ete" ? " (hors été)" : "") + ", " + nombre(f.nbDetections) + " détections de feux probables.";
      aideAnnee.classList.remove("cache");
      if (annee) {
        var eps = res[1][annee + "-" + saison] || [];
        poserEtiquettes(eps.map(function (e, i) { return { nom: nomCourt(e), couleur: F.couleurs[i], lat: e.lat, lon: e.lon }; }));
        majTableEpisodes(eps);
      } else {
        poserEtiquettes(etiquettesOrigine);
        majTableEpisodes(null);
      }
    }).catch(function (e) {
      resume.textContent = "Les mailles en feu n'ont pas pu être chargées (" + e.message + "). " +
        "En local, servez le site avec « python -m http.server ». Choisissez « Toutes les détections » pour la carte complète.";
    });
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
    if (choixPeriode.value) p.push("annee=" + choixPeriode.value);
    if (choixPeriode.value && choixSaison.value !== "tout") p.push("saison=" + choixSaison.value);
    if (choixDep.value) p.push("dep=" + choixDep.value);
    history.replaceState(null, "", p.length ? "#" + p.join("&") : location.pathname + location.search);
  }

  document.getElementById("filtres-carte").addEventListener("submit", function (e) { e.preventDefault(); });
  choixPeriode.addEventListener("change", function () { appliquerPeriode(); adresse(); });
  choixSaison.addEventListener("change", function () { appliquerPeriode(); adresse(); });
  choixFeux.addEventListener("change", function () { appliquerPeriode(); adresse(); });
  choixDep.addEventListener("change", function () { zoomer(); adresse(); });
  graphique.on("plotly_afterplot", placer);

  window.addEventListener("load", function () {
    poserEtiquettes(etiquettes);
    var params = {};
    location.hash.replace(/^#/, "").split("&").forEach(function (p) { var kv = p.split("="); params[kv[0]] = kv[1]; });
    if (params.dep && F.emprises[params.dep]) { choixDep.value = params.dep; zoomer(); }
    if (params.feux && choixFeux.querySelector('option[value="' + params.feux + '"]')) choixFeux.value = params.feux;
    if (params.annee && choixPeriode.querySelector('option[value="' + params.annee + '"]')) {
      choixPeriode.value = params.annee;
      if (params.saison && choixSaison.querySelector('option[value="' + params.saison + '"]')) choixSaison.value = params.saison;
    }
    appliquerPeriode(); // par défaut : les grands feux des 30 derniers jours
  });
})();

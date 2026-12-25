/* Recherche par commune : « des feux près de chez moi ? ».
   Tout se passe dans le navigateur, sur les fichiers JSON préparés par le pipeline :
   l'index des communes (chargé à la première frappe), puis seulement les tuiles de 1°
   autour de la commune choisie et les feux déclarés de son département.
   La recherche est gardée dans l'adresse (#commune=33225&rayon=5) : le lien se partage. */
(function () {
  "use strict";
  var P = JSON.parse(document.getElementById("parametres-recherche").textContent);
  var MOT = P.mot || "commune", BASE = "donnees/explorer/";
  var ESPACE = " ";
  var JOUR_ZERO = Date.parse(P.jour_zero + "T00:00:00Z");
  var MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];
  var champ = document.getElementById("champ-commune");
  var liste = document.getElementById("liste-communes");
  var choixRayon = document.getElementById("choix-rayon");
  var choixSaison = document.getElementById("choix-saison");
  var choixFeux = document.getElementById("choix-feux");
  var etat = document.getElementById("etat-recherche");
  var communes = null, chargement = null, indexTuiles = null, cache = {}, choisie = null, proposees = [], active = -1;

  var AUCUN = { commune: [], date: [], ha: [], vu: [], n: [] }; // aucun feu déclaré

  function nombre(v, dec) {
    var t = Number(v).toFixed(dec || 0).split(".");
    t[0] = t[0].replace(/\B(?=(\d{3})+(?!\d))/g, ESPACE);
    return t.join(",");
  }
  function dateDuJour(j) { return new Date(JOUR_ZERO + j * 86400000); }
  function dateFr(d) {
    return (d.getUTCDate() === 1 ? "1er" : d.getUTCDate()) + " " + MOIS[d.getUTCMonth()] + " " + d.getUTCFullYear();
  }
  function json(chemin) {
    if (!cache[chemin]) {
      cache[chemin] = fetch(BASE + chemin).then(function (r) {
        if (!r.ok) throw new Error(chemin + " : " + r.status);
        return r.json();
      });
    }
    return cache[chemin];
  }
  // « Saint-Étienne » et « st etienne » se rejoignent : sans accents, tirets ni apostrophes.
  function normaliser(t) {
    return t.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()
      .replace(/[-'’]/g, " ").replace(/\bste\b/g, "sainte").replace(/\bst\b/g, "saint")
      .replace(/\s+/g, " ").trim();
  }

  function chargerCommunes() {
    if (!chargement) {
      etat.textContent = "Chargement de l'index des " + MOT + "s…";
      chargement = json("communes.json").then(function (c) {
        c.cle = c.nom.map(normaliser);
        communes = c;
        etat.textContent = "";
        return c;
      }).catch(function (e) {
        etat.textContent = "L'index des " + MOT + "s n'a pas pu être chargé (" + e.message + "). " +
          "En local, servez le site avec « python -m http.server » au lieu d'ouvrir le fichier.";
        throw e;
      });
    }
    return chargement;
  }

  function proposer() {
    var q = normaliser(champ.value);
    if (!communes || q.length < 2) { fermer(); return; }
    var debut = [], milieu = [];
    for (var i = 0; i < communes.cle.length && debut.length < 8; i++) {
      var k = communes.cle[i];
      if (k.indexOf(q) === 0) debut.push(i);
      else if (milieu.length < 8 && k.indexOf(q) > 0) milieu.push(i);
    }
    // À nom égal, la plus courte d'abord (« Lyon » avant « Lyons-la-Forêt »).
    debut.sort(function (a, b) { return communes.cle[a].length - communes.cle[b].length; });
    proposees = debut.concat(milieu).slice(0, 8);
    liste.innerHTML = "";
    proposees.forEach(function (i, n) {
      var li = document.createElement("li");
      li.id = "commune-" + n;
      li.setAttribute("role", "option");
      li.textContent = communes.nom[i] + " ";
      var s = document.createElement("small");
      s.textContent = "(" + communes.dep[i] + ")";
      li.appendChild(s);
      li.addEventListener("mousedown", function (e) { e.preventDefault(); choisir(i); });
      liste.appendChild(li);
    });
    if (!proposees.length) {
      var vide = document.createElement("li");
      vide.textContent = P.mot ? "Aucune localité ne correspond." : "Aucune commune de métropole ne correspond.";
      liste.appendChild(vide);
    }
    active = -1;
    liste.classList.remove("cache");
    champ.setAttribute("aria-expanded", "true");
  }
  function fermer() {
    liste.classList.add("cache");
    champ.setAttribute("aria-expanded", "false");
    champ.removeAttribute("aria-activedescendant");
  }
  function surligner(n) {
    var items = liste.querySelectorAll("li[role=option]");
    if (!items.length) return;
    active = (n + items.length) % items.length;
    items.forEach(function (li, k) { li.setAttribute("aria-selected", k === active ? "true" : "false"); });
    champ.setAttribute("aria-activedescendant", items[active].id);
  }

  function choisir(i) {
    choisie = i;
    champ.value = communes.nom[i];
    fermer();
    chercher();
  }

  function distanceKm(lat1, lon1, lat2, lon2) {
    var r = Math.PI / 180, dlat = (lat2 - lat1) * r, dlon = (lon2 - lon1) * r;
    var a = Math.sin(dlat / 2) * Math.sin(dlat / 2) +
      Math.cos(lat1 * r) * Math.cos(lat2 * r) * Math.sin(dlon / 2) * Math.sin(dlon / 2);
    return 6371 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  }
  function tuilesAutour(lat, lon, rayon) {
    var dlat = rayon / 111.32, dlon = rayon / (111.32 * Math.cos(lat * Math.PI / 180)), t = P.taille_tuile;
    var noms = [];
    for (var a = Math.floor((lat - dlat) / t); a <= Math.floor((lat + dlat) / t); a++) {
      for (var o = Math.floor((lon - dlon) / t); o <= Math.floor((lon + dlon) / t); o++) noms.push(a + "_" + o);
    }
    return noms;
  }
  function dansLaSaison(d, saison) {
    var m = d.getUTCMonth() + 1, ete = m >= P.mois_ete[0] && m <= P.mois_ete[1];
    return saison === "tout" || (saison === "ete" ? ete : !ete);
  }
  function cercle(lat, lon, rayon) {
    var pts = { lat: [], lon: [] };
    for (var k = 0; k <= 72; k++) {
      var a = (k / 72) * 2 * Math.PI;
      pts.lat.push(lat + (rayon / 111.32) * Math.sin(a));
      pts.lon.push(lon + (rayon / (111.32 * Math.cos(lat * Math.PI / 180))) * Math.cos(a));
    }
    return pts;
  }

  function chercher() {
    if (choisie === null) return;
    var i = choisie, lat = communes.lat[i], lon = communes.lon[i], dep = communes.dep[i];
    var rayon = Number(choixRayon.value), saison = choixSaison.value, feux = choixFeux.value;
    etat.textContent = "Recherche des feux autour de " + communes.nom[i] + "…";
    var lien = "#commune=" + communes.code[i] + "&rayon=" + rayon + (saison !== "tout" ? "&saison=" + saison : "") +
      (feux !== "grands" ? "&feux=" + feux : "");
    history.replaceState(null, "", lien);
    indexTuiles = indexTuiles || json("mailles/index.json");
    Promise.all([
      indexTuiles.then(function (existantes) {
        var voulues = tuilesAutour(lat, lon, rayon).filter(function (t) { return existantes.indexOf(t) >= 0; });
        return Promise.all(voulues.map(function (t) { return json("mailles/" + t + ".json"); }));
      }),
      P.declares === false ? AUCUN : json("bdiff/" + dep + ".json").catch(function () { return AUCUN; })
    ]).then(function (res) {
      afficher(i, rayon, saison, feux, res[0], res[1], lien);
      etat.textContent = "";
    }).catch(function (e) {
      etat.textContent = "Les données n'ont pas pu être chargées (" + e.message + ").";
    });
  }

  function afficher(i, rayon, saison, feux, tuiles, bdiff, lien) {
    var lat = communes.lat[i], lon = communes.lon[i];
    var points = [];
    tuiles.forEach(function (t) {
      for (var k = 0; k < t.j.length; k++) {
        var grand = t.g ? t.g[k] === 1 : t.e[k] >= P.seuil;
        if (feux === "grands" && !grand) continue;
        var d = dateDuJour(t.j[k]);
        if (!dansLaSaison(d, saison)) continue;
        var km = distanceKm(lat, lon, t.lat[k], t.lon[k]);
        if (km <= rayon) points.push({ lat: t.lat[k], lon: t.lon[k], j: t.j[k], d: d, n: t.n[k], frp: t.frp[k], e: t.e[k], g: grand, km: km });
      }
    });
    var dernier = points.reduce(function (m, p) { return p.j > m ? p.j : m; }, -1);
    var parAnnee = {};
    points.forEach(function (p) { var a = p.d.getUTCFullYear(); parAnnee[a] = (parAnnee[a] || 0) + 1; });
    var debut = P.annee_debut || Number(P.jour_zero.slice(0, 4)), fin = new Date().getUTCFullYear();
    var tous = points.length ? points : [];
    if (tous.length) debut = Math.min(debut, tous[0].d.getUTCFullYear());

    document.getElementById("titre-commune").textContent =
      communes.nom[i] + " (" + communes.dep[i] + "), dans un rayon de " + rayon + " km" +
      (saison === "ete" ? ", en été" : saison === "hors_ete" ? ", hors été" : "");
    document.getElementById("r-mailles").textContent = nombre(points.length);
    document.getElementById("r-mailles-libelle").textContent = "km² en feu" +
      (feux === "grands" ? " dans de grands feux" : "") + ", cumulés jour après jour";
    var genre = feux === "grands" ? "grand feu" : "feu probable";
    document.getElementById("r-annees-libelle").textContent = "années avec au moins un " + genre;
    document.getElementById("r-dernier-libelle").textContent = "dernier " + genre + " vu" +
      (saison === "tout" ? "" : saison === "ete" ? " en été" : " hors été");
    document.getElementById("r-annees").textContent = Object.keys(parAnnee).length;
    document.getElementById("r-dernier").textContent = dernier >= 0 ? dateFr(dateDuJour(dernier)) : "aucun";
    var declares = [];
    for (var k = 0; k < bdiff.commune.length; k++) {
      if (bdiff.commune[k] === communes.code[i]) declares.push({ date: bdiff.date[k], ha: bdiff.ha[k], vu: bdiff.vu[k], n: bdiff.n[k] });
    }
    if (P.declares !== false) document.getElementById("r-bdiff").textContent = nombre(declares.length);
    document.getElementById("resultat").classList.remove("cache");

    // Carte : cercle de recherche, centre de la commune, points récents et anciens.
    var g = document.getElementById("carte-recherche");
    var recent = dernier >= 0 ? (Date.now() - JOUR_ZERO) / 86400000 - 365 : 0;
    function trace(nom, pts, couleur, taille) {
      return {
        type: "scattermap", mode: "markers", name: nom, lat: pts.map(function (p) { return p.lat; }),
        lon: pts.map(function (p) { return p.lon; }),
        marker: { size: taille, color: couleur, opacity: 0.85 },
        text: pts.map(function (p) {
          return dateFr(p.d) + "<br>" + p.n + " détection(s)" + (p.frp !== null ? ", " + nombre(p.frp, 1) + " MW" : "") +
            "<br>" + (!p.g ? "Petit feu" + (P.mot ? "" : " (moins de " + P.seuil + " km²)") : "Grand feu · " + nombre(p.e) + " km² en feu") + ", à " + nombre(p.km, 1) + " km du centre de la " + MOT;
        }),
        hovertemplate: "%{text}<extra></extra>"
      };
    }
    var c = cercle(lat, lon, rayon);
    var traces = [
      { type: "scattermap", mode: "lines", name: "Rayon de " + rayon + " km", lat: c.lat, lon: c.lon,
        line: { color: "#a8a6a2", width: 1.5 }, hoverinfo: "skip" },
      trace("Avant", points.filter(function (p) { return p.j < recent; }), P.couleurs.ancien, 7),
      trace("12 derniers mois", points.filter(function (p) { return p.j >= recent; }), P.couleurs.recent, 10),
      { type: "scattermap", mode: "markers", name: communes.nom[i], lat: [lat], lon: [lon],
        marker: { size: 12, color: "#ecebe9", symbol: "circle" }, hovertemplate: "Centre de " + communes.nom[i].replace(/</g, "") + "<extra></extra>" }
    ];
    // Zoom : le cercle tient dans la carte, dans sa plus petite dimension.
    var hauteur = Math.min(g.clientHeight || 460, g.clientWidth || 460) * 0.8;
    var zoom = Math.log2((78271 * Math.cos(lat * Math.PI / 180) * hauteur) / (2 * rayon * 1000));
    // La carte a été dessinée dans une section cachée : sa taille et son cadrage restent figés,
    // et un relayout est ignoré. On la reconstruit donc, cadrage compris, à chaque recherche.
    var mise = JSON.parse(JSON.stringify(g.layout));
    mise.map = Object.assign({}, mise.map, { center: { lat: lat, lon: lon }, zoom: zoom });
    delete mise.width; delete mise.height;
    mise.height = 460;
    // Sans barre d'outils : la molette et le glisser suffisent pour zoomer et se déplacer.
    var config = { displayModeBar: false, responsive: true, locale: "fr", topojsonURL: "./" };
    Plotly.purge(g);
    Plotly.newPlot(g, traces, mise, config);
    Plotly.Plots.resize(document.getElementById("recherche-annees"));

    // Barres par année, de la première année de données à aujourd'hui.
    var annees = [], valeurs = [];
    for (var a = debut; a <= fin; a++) { annees.push(a); valeurs.push(parAnnee[a] || 0); }
    var b = document.getElementById("recherche-annees");
    Plotly.restyle(b, { x: [annees], y: [valeurs] });
    remplir("#table-annees tbody", annees.map(function (a, k) { return [a, [nombre(valeurs[k])]]; }));

    // Les 10 jours les plus actifs.
    var parJour = {};
    points.forEach(function (p) {
      var j = parJour[p.j] || (parJour[p.j] = { j: p.j, m: 0, n: 0, frp: 0, km: Infinity });
      j.m += 1; j.n += p.n; j.frp += p.frp || 0; j.km = Math.min(j.km, p.km);
    });
    var jours = Object.keys(parJour).map(function (k) { return parJour[k]; })
      .sort(function (x, y) { return y.m - x.m || y.n - x.n || y.j - x.j; }).slice(0, 10);
    remplir("#table-jours tbody", jours.map(function (j) {
      return [dateFr(dateDuJour(j.j)), nombre(j.m), nombre(j.n), nombre(j.frp, 1), nombre(j.km, 1) + " km"];
    }), feux === "grands" ? "Aucun grand feu vu dans ce rayon. Essayez « Tous les feux probables » ou un rayon plus large."
      : "Aucun feu probable vu dans ce rayon.", 5);
    if (P.declares !== false) remplir("#table-bdiff tbody", declares.map(function (f) {
      return [dateFr(new Date(f.date + "T00:00:00Z")), f.ha === null ? "–" : nombre(f.ha, f.ha < 10 ? 2 : 0),
        f.vu ? "oui (" + f.n + " détection" + (f.n > 1 ? "s" : "") + ")" : "non", nombre(f.n)];
    }), "Aucun feu de forêt déclaré dans la commune depuis 2006.", 4);
    var a2 = document.getElementById("lien-recherche");
    a2.href = lien;
    a2.textContent = location.href.split("#")[0] + lien;
  }

  function remplir(selecteur, lignes, vide, colonnes) {
    var tbody = document.querySelector(selecteur);
    tbody.innerHTML = "";
    if (!lignes.length) {
      var tr = document.createElement("tr"), td = document.createElement("td");
      td.colSpan = colonnes; td.textContent = vide; tr.appendChild(td); tbody.appendChild(tr);
      return;
    }
    lignes.forEach(function (l) {
      var tr = document.createElement("tr");
      l.forEach(function (v, k) {
        var td = document.createElement("td");
        td.textContent = v;
        if (k > 0 && /^[\d\s ,–]+( km)?$/.test(v)) td.className = "nombre";
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  }

  champ.addEventListener("focus", chargerCommunes);
  champ.addEventListener("input", function () { chargerCommunes().then(proposer); });
  champ.addEventListener("keydown", function (e) {
    if (e.key === "ArrowDown") { e.preventDefault(); if (liste.classList.contains("cache")) proposer(); surligner(active + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); surligner(active - 1); }
    else if (e.key === "Enter") { e.preventDefault(); if (proposees.length) choisir(proposees[Math.max(active, 0)]); }
    else if (e.key === "Escape") fermer();
  });
  champ.addEventListener("blur", function () { setTimeout(fermer, 150); });
  choixRayon.addEventListener("change", chercher);
  choixSaison.addEventListener("change", chercher);
  choixFeux.addEventListener("change", chercher);

  document.getElementById("form-recherche").addEventListener("submit", function (e) { e.preventDefault(); });

  // Recherche reprise de l'adresse (lien partagé, ou lien suivi depuis une autre page).
  function depuisAdresse() {
    var params = {};
    location.hash.replace(/^#/, "").split("&").forEach(function (p) {
      var kv = p.split("=");
      params[kv[0]] = decodeURIComponent(kv[1] || "");
    });
    if (params.rayon && choixRayon.querySelector('option[value="' + params.rayon + '"]')) choixRayon.value = params.rayon;
    choixFeux.value = params.feux === "tous" ? "tous" : "grands";
    choixSaison.value = params.saison && choixSaison.querySelector('option[value="' + params.saison + '"]') ? params.saison : "tout";
    if (!params.commune) return;
    chargerCommunes().then(function (c) {
      var i = c.code.indexOf(params.commune);
      if (i >= 0 && i !== choisie) choisir(i);
      else if (i >= 0) chercher();
    });
  }
  window.addEventListener("hashchange", depuisAdresse);
  if (document.readyState === "complete") depuisAdresse(); else window.addEventListener("load", depuisAdresse);
})();

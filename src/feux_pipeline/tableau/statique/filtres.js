/* Filtres de période (année, saison) de l'accueil et des régions.
   Les données (mailles-jours par année, saison et département) sont écrites dans la page :
   aucun appel réseau, les filtres marchent aussi en ouvrant le site sans serveur.
   Le choix est gardé dans l'adresse (#annee=2022&saison=ete) : le lien se partage. */
(function () {
  "use strict";
  var bloc = document.getElementById("donnees-filtres");
  if (!bloc) return;
  var D = JSON.parse(bloc.textContent);
  var choixAnnee = document.getElementById("filtre-annee");
  var choixSaison = document.getElementById("filtre-saison");
  var choixFeux = document.getElementById("filtre-feux");
  var resume = document.getElementById("filtre-resume");
  var DEFAUT = choixAnnee.value; // avant de lire l'adresse
  var ESPACE = " ";
  var COULEURS = D.couleurs; // graphiques.COULEURS_CARTE, du moins au plus brûlé
  var LIBELLE_SAISON = { tout: "", ete: ", été (juin à octobre)", hors_ete: ", hors été" };

  function nombre(v, dec) {
    var t = Number(v).toFixed(dec || 0).split(".");
    t[0] = t[0].replace(/\B(?=(\d{3})+(?!\d))/g, ESPACE);
    return t.join(",");
  }

  // Somme par département des lignes qui passent le filtre.
  // « grands » : seulement les mailles des épisodes d'au moins D.seuil mailles-jours.
  function parDepartement(annee, depuis, saison, feux) {
    var res = {}, grands = feux === "grands";
    var M = grands ? D.g : D.m, DET = grands ? D.dg : D.d, FRP = grands ? D.frpg : D.frp;
    for (var i = 0; i < D.a.length; i++) {
      if (annee && (depuis ? D.a[i] < annee : D.a[i] !== annee)) continue;
      if (saison === "ete" && !D.ete[i]) continue;
      if (saison === "hors_ete" && D.ete[i]) continue;
      if (!M[i]) continue;
      var r = res[D.dep[i]] || (res[D.dep[i]] = { m: 0, d: 0, frp: null, ete: 0 });
      r.m += M[i];
      r.d += DET[i];
      if (D.ete[i]) r.ete += M[i];
      if (FRP[i] !== null && (r.frp === null || FRP[i] > r.frp)) r.frp = FRP[i];
    }
    return res;
  }

  // Mêmes classes que graphiques.bornes_classes : des quantiles, bornes arrondies.
  function arrondi(v) {
    if (v < 100) return Math.round(v);
    var p = Math.pow(10, String(Math.floor(v)).length - 2);
    return Math.round(v / p) * p;
  }
  function bornes(valeurs) {
    var t = valeurs.filter(function (v) { return v > 0; }).sort(function (a, b) { return a - b; });
    var res = [];
    if (!t.length) return res;
    for (var k = 1; k < COULEURS.length; k++) {
      var b = arrondi(t[Math.min(t.length - 1, Math.floor((k * t.length) / COULEURS.length))]);
      if (b > 0 && (!res.length || b > res[res.length - 1])) res.push(b);
    }
    return res;
  }

  function majCarte(parDep) {
    var g = document.getElementById("carte-departements");
    if (!g || !g.data) return;
    var codes = g.data[0].locations;
    var brutes = codes.map(function (c) { return parDep[c] ? parDep[c].m : 0; });
    var b = bornes(brutes), nb = b.length + 1;
    var couleurs = COULEURS.slice(COULEURS.length - nb);
    var echelle = [];
    couleurs.forEach(function (c, k) { echelle.push([k / nb, c], [(k + 1) / nb, c]); });
    var max = Math.max.apply(null, brutes.concat([1]));
    var lim = [0].concat(b, [max + 1]);
    var textes = [];
    for (var k = 0; k < nb; k++) {
      if (k === 0 && nb > 1) textes.push("moins de " + nombre(lim[1]));
      else if (k === nb - 1) textes.push(nombre(lim[k]) + " et plus");
      else textes.push(nombre(lim[k]) + " à " + nombre(lim[k + 1] - 1));
    }
    var classes = brutes.map(function (v) { return b.filter(function (x) { return v >= x; }).length; });
    var noms = g.data[0].customdata.map(function (c) { return c[0]; });
    Plotly.restyle(g, {
      z: [classes],
      zmax: [nb - 0.5],
      colorscale: [echelle],
      customdata: [noms.map(function (n, i) { return [n, brutes[i]]; })],
      "colorbar.tickvals": [Array.from({ length: nb }, function (_, i) { return i; })],
      "colorbar.ticktext": [textes]
    });
  }

  // Comme graphiques._deux_lignes : un nom long est coupé vers son milieu.
  function deuxLignes(nom) {
    var i = -1;
    if (nom.length > 24) for (var k = 0; k < nom.length; k++) {
      if (nom[k] === " " && (i < 0 || Math.abs(k - nom.length / 2) < Math.abs(i - nom.length / 2))) i = k;
    }
    return i < 0 ? nom : nom.slice(0, i) + "<br>" + nom.slice(i + 1);
  }
  function majBarres(id, noms, valeurs) {
    var g = document.getElementById(id);
    if (!g || !g.data) return;
    var max = Math.max.apply(null, valeurs.concat([1]));
    Plotly.react(g, [Object.assign({}, g.data[0], { x: valeurs, y: noms.map(deuxLignes) })],
      Object.assign({}, g.layout, { xaxis: Object.assign({}, g.layout.xaxis, { range: [0, max * 1.4], autorange: false }) }));
  }

  // Une cellule par valeur ; une valeur entre crochets est un nombre, alignée à droite.
  function cellules(tr, valeurs) {
    tr.innerHTML = "";
    valeurs.forEach(function (v) {
      var td = document.createElement("td");
      if (Array.isArray(v)) { td.className = "nombre"; v = v[0]; }
      td.textContent = v;
      tr.appendChild(td);
    });
  }

  function majRegions(parDep) {
    var parRegion = {};
    Object.keys(D.regions).forEach(function (r) { parRegion[r] = { m: 0, d: 0 }; });
    Object.keys(parDep).forEach(function (c) {
      var dep = D.departements[c];
      if (!dep || !parRegion[dep.region]) return;
      parRegion[dep.region].m += parDep[c].m;
      parRegion[dep.region].d += parDep[c].d;
    });
    var regions = Object.keys(parRegion).map(function (r) {
      return { nom: r, m: parRegion[r].m, d: parRegion[r].d, dens: (parRegion[r].m * 10000) / D.regions[r] };
    });
    var parVolume = regions.slice().sort(function (a, b) { return b.m - a.m || a.nom.localeCompare(b.nom); });
    var parDensite = regions.slice().sort(function (a, b) { return b.dens - a.dens || a.nom.localeCompare(b.nom); });
    majBarres("regions-total", parVolume.map(function (r) { return r.nom; }), parVolume.map(function (r) { return r.m; }));
    majBarres("regions-densite", parDensite.map(function (r) { return r.nom; }), parDensite.map(function (r) { return Math.round(r.dens); }));

    var tbody = document.querySelector("#table-regions tbody");
    if (tbody) {
      tbody.innerHTML = "";
      parVolume.forEach(function (r) {
        var tr = document.createElement("tr");
        cellules(tr, [r.nom, [nombre(r.m)], [nombre(r.d)], [nombre(r.dens)]]);
        tbody.appendChild(tr);
      });
    }
    var tbodyDep = document.querySelector("#table-departements tbody");
    if (tbodyDep) {
      var deps = Object.keys(parDep).filter(function (c) { return D.departements[c] && parDep[c].m > 0; })
        .sort(function (a, b) { return parDep[b].m - parDep[a].m || a.localeCompare(b); }).slice(0, 15);
      tbodyDep.innerHTML = "";
      deps.forEach(function (c) {
        var dep = D.departements[c], v = parDep[c];
        var tr = document.createElement("tr");
        var ligne = [dep.nom + (D.unite ? "" : " (" + c + ")"), dep.region, [nombre(v.m)], [nombre(v.d)],
          [nombre((v.m * 10000) / dep.km2)], [nombre((100 * v.ete) / v.m) + " %"],
          [v.frp === null ? "–" : nombre(v.frp, 1)]];
        if (D.unite) ligne.splice(5, 1); // Australie : pas de colonne « Part en été »
        cellules(tr, ligne);
        tbodyDep.appendChild(tr);
      });
      if (!deps.length) {
        var tr = document.createElement("tr");
        tr.innerHTML = '<td colspan="7">Aucun feu sur cette période.</td>';
        tbodyDep.appendChild(tr);
      }
    }
  }

  function appliquer() {
    var depuis = choixAnnee.value.indexOf("depuis-") === 0;
    var annee = choixAnnee.value ? Number(choixAnnee.value.replace("depuis-", "")) : null;
    var saison = choixSaison.value, feux = choixFeux.value;
    var parDep = parDepartement(annee, depuis, saison, feux);
    var total = 0, touches = 0;
    Object.keys(parDep).forEach(function (c) { if (D.departements[c]) { total += parDep[c].m; if (parDep[c].m > 0) touches++; } });
    if (resume) {
      resume.textContent = nombre(total) + " km² en feu" + (feux === "grands" ? " dans de grands feux" : "") +
        ", " + touches + (D.unite || " départements touchés") +
        (annee ? (depuis ? " depuis " : " en ") + annee : " sur toute la période") + LIBELLE_SAISON[saison] + ".";
    }
    majCarte(parDep);
    if (document.getElementById("regions-total")) majRegions(parDep);
    var params = [];
    if (choixAnnee.value !== DEFAUT) params.push("annee=" + choixAnnee.value);
    if (saison !== "tout") params.push("saison=" + saison);
    if (feux !== "grands") params.push("feux=" + feux);
    history.replaceState(null, "", params.length ? "#" + params.join("&") : location.pathname + location.search);
  }

  // Choix repris de l'adresse (lien partagé).
  location.hash.replace(/^#/, "").split("&").forEach(function (p) {
    var kv = p.split("=");
    if (kv[0] === "annee" && choixAnnee.querySelector('option[value="' + kv[1] + '"]')) choixAnnee.value = kv[1];
    if (kv[0] === "feux" && choixFeux.querySelector('option[value="' + kv[1] + '"]')) choixFeux.value = kv[1];
    if (kv[0] === "saison" && choixSaison.querySelector('option[value="' + kv[1] + '"]')) choixSaison.value = kv[1];
  });
  choixAnnee.form.addEventListener("submit", function (e) { e.preventDefault(); });
  choixAnnee.addEventListener("change", appliquer);
  choixSaison.addEventListener("change", appliquer);
  choixFeux.addEventListener("change", appliquer);
  if (document.readyState === "complete") appliquer();
  else window.addEventListener("load", appliquer);
})();

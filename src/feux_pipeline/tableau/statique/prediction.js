/* Choix du jour sur la page Prédiction.
   Les scores de chaque jour noté sont écrits dans la page (bloc JSON) : aucun appel réseau.
   Le jour choisi est gardé dans l'adresse (#jour=2026-12-20) : le lien se partage. */
(function () {
  "use strict";
  var bloc = document.getElementById("donnees-risque");
  var choix = document.getElementById("choix-jour");
  if (!bloc || !choix) return;
  var D = JSON.parse(bloc.textContent);
  var ESPACE = " ";
  var MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
    "septembre", "octobre", "novembre", "décembre"];
  var STATUTS = {
    prevision: "<strong>Prévision</strong> : la météo de ce jour vient des prévisions d'Open-Meteo, qui deviennent moins fiables au-delà de quelques jours.",
    recalcule: "<strong>Recalculé après coup</strong> avec la météo observée : le modèle a appris sur ces jours, le score y est donc plus juste qu'il ne l'aurait été ce jour-là.",
    annonce: "<strong>Risque annoncé</strong> ce jour-là."
  };
  var METEO_PREVUE = " La météo vient des <strong>prévisions</strong> d'Open-Meteo : elle peut différer de celle observée.";

  function nombre(v, dec) {
    if (v === null || v === undefined) return "–";
    var t = Number(v).toFixed(dec || 0).split(".");
    t[0] = t[0].replace(/\B(?=(\d{3})+(?!\d))/g, ESPACE);
    return t.join(",");
  }
  // Comme risque._une_chance_sur.
  function chance(p) {
    if (p <= 0) return "moins de 1 sur 1 000 000";
    var n = 1 / p;
    if (n < 1.5) return "presque certain";
    var puissance = Math.pow(10, Math.max(0, String(Math.floor(n)).length - 2));
    return "1 sur " + nombre(Math.round(n / puissance) * puissance);
  }
  function dateFr(iso) {
    if (!iso) return "–";
    var t = iso.split("-").map(Number);
    return (t[2] === 1 ? "1er" : t[2]) + " " + MOIS[t[1] - 1] + " " + t[0];
  }
  // « Gard (30) » ; en Australie, le code ne dit rien au lecteur.
  function nom(code) { return (D.noms[code] || code) + (D.sansCode ? "" : " (" + code + ")"); }
  function texte(id, valeur) {
    var el = document.getElementById(id);
    if (el) el.textContent = valeur;
  }

  function majCarte(lignes) {
    var g = document.getElementById("carte-risque");
    if (!g || !g.data) return;
    var avec = {}, codes = [], z = [], textes = [];
    lignes.forEach(function (l) { avec[l[0]] = l; });
    var tous = g.data.reduce(function (acc, t) { return acc.concat(t.locations); }, []);
    tous.forEach(function (c) {
      var l = avec[c];
      if (!l) return;
      codes.push(c);
      z.push(l[1]);
      textes.push("<b>" + nom(c) + "</b><br>Risque " +
        D.niveaux[l[1]].toLowerCase() + " (" + chance(l[2]) + ")");
    });
    var haut = D.niveaux.length - 1; // « Très élevé » : contour clair, comme graphiques.carte_niveaux
    Plotly.restyle(g, {
      locations: [codes], z: [z], text: [textes],
      "marker.line.color": [z.map(function (k) { return k === haut ? "#ecebe9" : "#45484f"; })],
      "marker.line.width": [z.map(function (k) { return k === haut ? 1.5 : 0.6; })]
    }, [0]);
    if (g.data.length > 1) {
      var sans = tous.filter(function (c) { return !avec[c]; });
      Plotly.restyle(g, {
        locations: [sans], z: [sans.map(function () { return 0; })],
        text: [sans.map(function (c) { return "<b>" + nom(c) + "</b><br>pas de score"; })]
      }, [1]);
    }
  }

  function majTable(lignes) {
    var tbody = document.querySelector("#table-risque tbody");
    if (!tbody) return;
    tbody.innerHTML = "";
    lignes.forEach(function (l) {
      var tr = document.createElement("tr");
      var valeurs = [
        nom(l[0]), D.niveaux[l[1]], [chance(l[2])],
        [nombre(l[3], 1)], [nombre(l[4])], [nombre(l[5])], [nombre(l[6])], [nombre(l[7])]
      ];
      valeurs.forEach(function (v) {
        var td = document.createElement("td");
        if (Array.isArray(v)) { td.className = "nombre"; v = v[0]; }
        td.textContent = v;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
  }

  function afficher(iso) {
    var j = D.jours[iso];
    if (!j) {
      texte("resume-jour", "Pas de score pour le " + dateFr(iso) + ".");
      return;
    }
    var lignes = j.d.slice().sort(function (a, b) { return b[2] - a[2] || a[0].localeCompare(b[0]); });
    texte("resume-jour", "");
    texte("jour-texte", dateFr(iso));
    texte("calcule-texte", dateFr(j.calcule));
    texte("modele-texte", dateFr(j.modele));
    var statut = document.getElementById("statut-jour");
    if (statut) statut.innerHTML = STATUTS[j.statut] + (j.statut === "annonce" && j.prevue ? METEO_PREVUE : "");
    document.querySelectorAll(".tuile .valeur[data-niveau]").forEach(function (el) {
      var k = Number(el.getAttribute("data-niveau"));
      el.textContent = lignes.filter(function (l) { return l[1] === k; }).length;
    });
    majCarte(lignes);
    majTable(lignes);
  }

  choix.addEventListener("change", function () {
    if (!choix.value) return;
    history.replaceState(null, "", "#jour=" + choix.value);
    afficher(choix.value);
  });
  function depuisAdresse() {
    var m = /jour=(\d{4}-\d{2}-\d{2})/.exec(location.hash);
    if (m && D.jours[m[1]] && m[1] !== choix.value) {
      choix.value = m[1];
      afficher(m[1]);
    }
  }
  window.addEventListener("hashchange", depuisAdresse);
  depuisAdresse();
})();

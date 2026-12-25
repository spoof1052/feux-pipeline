/* Carte de chaleur des pages Saisons : l'année et les feux choisis, dans la figure et le tableau.
   Chaque trace porte dans meta ce qu'elle montre : [vue, "defaut" ou "tous"]. */
(function () {
  "use strict";
  var annee = document.getElementById("chaleur-annee");
  var tous = document.getElementById("chaleur-tous");
  var figure = document.getElementById("chaleur");
  if (!figure || !tous) return;
  function maj() {
    var genre = tous.checked ? "tous" : "defaut";
    var vue = annee ? annee.value : figure.data[0].meta[0];
    var visibles = figure.data.map(function (t) { return t.meta[0] === vue && t.meta[1] === genre; });
    Plotly.restyle(figure, { visible: visibles });
    var titre = document.getElementById("chaleur-titre"), corps = document.querySelector("#table-chaleur tbody");
    titre.textContent = (annee ? annee.selectedOptions[0].textContent + ", " : "") +
      (tous.checked ? "brûlages compris" : titre.dataset.sans);
    corps.textContent = "";
    figure.data.filter(function (t, i) { return visibles[i]; }).forEach(function (t) {
      t.y.forEach(function (nom, i) {
        var ligne = corps.insertRow();
        ligne.insertCell().textContent = nom.replace("<br>", " ");
        t.z[i].forEach(function (v) {
          var c = ligne.insertCell();
          c.className = "nombre";
          c.textContent = v === null ? "–" : v.toLocaleString("fr-FR");
        });
      });
    });
  }
  if (annee) annee.addEventListener("change", maj);
  tous.addEventListener("change", maj);
})();

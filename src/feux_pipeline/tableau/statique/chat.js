/* Chat sur les données du site. Les questions partent vers le proxy (dossier chat/ du dépôt),
   qui ajoute le résumé des données et garde la clé du service d'IA. Les réponses sont
   affichées en texte brut (textContent) : rien de ce qui revient n'est interprété en HTML.
   L'historique ne vit que dans la page : rien n'est stocké. */
(function () {
  "use strict";
  var panneau = document.getElementById("chat");
  var bouton = document.getElementById("chat-bouton");
  var fil = document.getElementById("chat-fil");
  var formulaire = document.getElementById("chat-formulaire");
  var champ = document.getElementById("chat-champ");
  var envoyer = formulaire.querySelector("button");
  var URL_CHAT = panneau.getAttribute("data-url");
  var historique = [];

  function bulle(texte, classe) {
    var p = document.createElement("p");
    p.className = "chat-bulle " + classe;
    p.textContent = texte;
    fil.appendChild(p);
    fil.scrollTop = fil.scrollHeight;
    return p;
  }

  function basculer(ouvrir) {
    panneau.hidden = !ouvrir;
    bouton.setAttribute("aria-expanded", String(ouvrir));
    if (ouvrir) champ.focus();
    else bouton.focus();
  }

  bouton.addEventListener("click", function () { basculer(panneau.hidden); });
  document.getElementById("chat-fermer").addEventListener("click", function () { basculer(false); });
  panneau.addEventListener("keydown", function (e) {
    if (e.key === "Escape") basculer(false);
  });

  champ.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      formulaire.requestSubmit();
    }
  });

  formulaire.addEventListener("submit", function (e) {
    e.preventDefault();
    var question = champ.value.trim();
    if (!question || envoyer.disabled) return;
    champ.value = "";
    bulle(question, "chat-question");
    historique.push({ role: "user", content: question });
    var attente = bulle("…", "chat-reponse chat-attente");
    envoyer.disabled = true;
    fetch(URL_CHAT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: historique.slice(-8) }),
    })
      .then(function (r) {
        return r.json().catch(function () { return {}; }).then(function (corps) {
          if (!r.ok || typeof corps.reponse !== "string") {
            throw new Error(corps.erreur || "Le service ne répond pas. Réessayez plus tard.");
          }
          return corps.reponse;
        });
      })
      .then(function (texte) {
        // Le texte reste brut : on retire seulement le gras Markdown (**...**) que le modèle
        // ajoute parfois malgré les consignes.
        texte = texte.replace(/\*\*([^*]+)\*\*/g, "$1");
        attente.textContent = texte;
        attente.classList.remove("chat-attente");
        historique.push({ role: "assistant", content: texte.slice(0, 4000) });
      })
      .catch(function (err) {
        historique.pop(); // la question sans réponse ne reste pas dans l'historique
        attente.textContent = err instanceof TypeError ? "Connexion impossible." : err.message;
        attente.className = "chat-bulle chat-erreur";
      })
      .then(function () {
        envoyer.disabled = false;
        fil.scrollTop = fil.scrollHeight;
      });
  });
})();

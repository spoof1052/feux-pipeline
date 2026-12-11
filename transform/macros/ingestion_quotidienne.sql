{# Exécutions de l'ingestion quotidienne, sans les rattrapages d'historique (feux-historique),
   dont l'identifiant contient « -historique- ». Les contrôles « dernière ingestion » et
   « capteur actif » ne doivent regarder que l'ingestion quotidienne : un rattrapage lancé à
   côté masquerait une panne, ou ferait passer les produits d'archive pour des capteurs muets. #}
{% macro est_ingestion_quotidienne(colonne='run_id') -%}
    {{ colonne }} not like '%-historique-%'
{%- endmacro %}

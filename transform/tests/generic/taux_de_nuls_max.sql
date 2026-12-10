{#
  Valeurs manquantes tolérées jusqu'à un certain taux (0.01 = 1 %).
  Renvoie une ligne (donc échoue) si le taux de NULL dépasse le seuil.
#}
{% test taux_de_nuls_max(model, column_name, max_ratio) %}

with mesure as (
    select
        count(*) as nb_lignes,
        count(*) filter (where {{ column_name }} is null) as nb_nuls
    from {{ model }}
)

select nb_lignes, nb_nuls, round(nb_nuls / nb_lignes, 4) as taux_nuls
from mesure
where nb_lignes > 0 and nb_nuls / nb_lignes > {{ max_ratio }}

{% endtest %}

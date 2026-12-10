{#
  Une colonne booléenne doit être vraie pour au moins une part des lignes.
  Sert de garde-fou contre une erreur systématique (latitude et longitude inversées, par
  exemple, donnerait 0 % de détections en France).
#}
{% test proportion_vraie_min(model, column_name, min_ratio) %}

with mesure as (
    select count(*) as nb_lignes, count(*) filter (where {{ column_name }}) as nb_vrais
    from {{ model }}
)

select nb_lignes, nb_vrais, round(nb_vrais / nb_lignes, 3) as proportion
from mesure
where nb_lignes > 0 and nb_vrais / nb_lignes < {{ min_ratio }}

{% endtest %}

{#
  Bornes : échoue pour chaque ligne dont la valeur sort de [min_value, max_value].
  Les NULL ne sont pas comptés ici (c'est le rôle de not_null ou de taux_de_nuls_max).
  `australie` : bornes [min, max] à utiliser à la place quand la base est australienne.
#}
{% test valeur_entre(model, column_name, min_value, max_value, australie=none) %}
{%- if australie and pays() == 'australie' %}{% set min_value, max_value = australie %}{% endif %}

select {{ column_name }} as valeur_hors_bornes
from {{ model }}
where {{ column_name }} is not null
  and ({{ column_name }} < {{ min_value }} or {{ column_name }} > {{ max_value }})

{% endtest %}

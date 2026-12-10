{#
  Une date d'observation ne peut pas être dans le futur (marge d'un jour pour les fuseaux).
#}
{% test pas_dans_le_futur(model, column_name, marge_jours=1) %}

select {{ column_name }} as date_future
from {{ model }}
where {{ column_name }} > current_date + {{ marge_jours }}

{% endtest %}

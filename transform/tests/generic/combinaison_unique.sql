{#
  Doublons sur plusieurs colonnes : une même combinaison ne doit apparaître qu'une fois.
  (Équivalent de dbt_utils.unique_combination_of_columns, sans dépendre d'un paquet.)
#}
{% test combinaison_unique(model, columns) %}

select {{ columns | join(', ') }}, count(*) as nb_occurrences
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1

{% endtest %}

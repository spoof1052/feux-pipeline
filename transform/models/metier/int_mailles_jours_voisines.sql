-- Couples de mailles-jours voisines dans l'espace et dans le temps (chaque couple dans les deux
-- sens) : les liens qui forment les épisodes de feu dans `fct_mailles_jours`.

{{ config(materialized='table') }}

select a.maille_jour_id as depart, b.maille_jour_id as arrivee
from {{ ref('int_mailles_jours') }} as a
inner join {{ ref('int_mailles_jours') }} as b
    on b.date_acquisition between a.date_acquisition - {{ var('episode_ecart_jours') }}
        and a.date_acquisition + {{ var('episode_ecart_jours') }}
    and abs(b.ligne - a.ligne) <= {{ var('episode_voisinage_mailles') }}
    and abs(b.colonne - a.colonne) <= {{ var('episode_voisinage_mailles') }}
    and b.maille_jour_id <> a.maille_jour_id

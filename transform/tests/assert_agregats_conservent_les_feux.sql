-- Cohérence entre couches : l'agrégat quotidien doit compter exactement les feux probables
-- de la table de faits. Un écart trahirait une jointure qui perd ou duplique des lignes.

with faits as (
    select count(*) as nb from {{ ref('fct_detections') }} where est_feu_probable
),

agregat as (
    select coalesce(sum(nb_detections), 0) as nb from {{ ref('agg_feux_jour_departement') }}
)

select faits.nb as nb_faits, agregat.nb as nb_agregat
from faits, agregat
where faits.nb <> agregat.nb

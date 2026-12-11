-- Cohérence entre couches : chaque détection retenue (après choix entre NRT et archive)
-- et localisée en France doit se retrouver une et une seule fois dans la table de faits.

with localisees as (
    select count(*) as nb from {{ ref('int_detections_retenues') }} where est_en_france
),

faits as (
    select count(*) as nb from {{ ref('fct_detections') }}
)

select localisees.nb as nb_localisees, faits.nb as nb_faits
from localisees, faits
where localisees.nb <> faits.nb

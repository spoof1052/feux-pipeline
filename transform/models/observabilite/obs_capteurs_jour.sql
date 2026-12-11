-- Observabilité : détections reçues par jour et par capteur, sur les jours effectivement
-- interrogés. Un capteur qui tombe à zéro pendant que les autres continuent se voit ici
-- (c'est ce que mesure aussi le contrôle « capteur muet »). Un jour sans ligne n'a pas
-- été interrogé pour ce capteur : ce n'est pas un zéro.

with jours_interroges as (

    select distinct
        source as produit_firms,
        cast(unnest(generate_series(window_start, window_end, interval 1 day)) as date) as jour
    from {{ source('meta', 'ingestion_windows') }}
    where status = 'success'

),

-- Capteurs demandés lors de la dernière ingestion. Un capteur retiré de la configuration
-- (VIIRS S-NPP à l'étape 2) garde son historique mais ne doit pas ressembler à une panne.
-- Les identifiants d'exécution commencent par leur horodatage : le plus grand est le dernier.
-- Les rattrapages d'historique (produits d'archive SP) n'en font pas partie.
actifs as (

    select distinct source as produit_firms
    from {{ source('meta', 'ingestion_windows') }}
    where run_id = (
        select max(run_id) from {{ source('meta', 'ingestion_windows') }}
        where {{ est_ingestion_quotidienne() }}
    )

),

detections as (

    select
        produit_firms,
        date_acquisition as jour,
        count(*) as nb_detections,
        count(*) filter (where classe_confiance <> 'faible') as nb_detections_fiables
    from {{ ref('stg_firms__detections') }}
    group by produit_firms, date_acquisition

)

select
    j.jour,
    j.produit_firms,
    coalesce(d.nb_detections, 0) as nb_detections,
    coalesce(d.nb_detections_fiables, 0) as nb_detections_fiables,
    j.produit_firms in (select produit_firms from actifs) as est_capteur_actif
from jours_interroges as j
left join detections as d using (produit_firms, jour)

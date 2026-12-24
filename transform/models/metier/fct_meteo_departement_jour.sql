-- Table de faits : chaque département de métropole, chaque jour, sa météo et ses feux.
--
-- Les variables du jour ne suffisent pas : un feu prend sur une végétation sèche, et la
-- sécheresse s'accumule. On ajoute donc des cumuls glissants (sur les jours du calendrier,
-- pas sur les lignes : un trou dans les données ne décale rien) :
--   - pluie des 7 et 30 derniers jours ;
--   - évapotranspiration des 30 derniers jours, et le bilan hydrique (pluie moins
--     évapotranspiration) : très négatif, le sol et la végétation s'assèchent ;
--   - jours depuis la dernière pluie d'au moins `pluie_min_mm`.
-- Puis les feux du même jour : mailles-jours en feu (tous types), et départ d'un grand feu
-- naturel (épisode `est_grand_feu` d'agg_episodes de type « végétation naturelle », dont
-- c'est le premier jour, attribué au département principal de l'épisode). Les écobuages,
-- brûlages agricoles, feux « mixte ou autre » et épisodes sans occupation du sol connue
-- ne sont pas des départs : ce sont surtout des feux allumés volontairement.
-- En Australie, un grand feu est celui du site : 20 km², ou 100 dans les savanes du nord.

{{ config(materialized='table') }}

with meteo as (

    select
        *,
        sum(precipitation_mm) over (
            partition by code_departement order by jour
            range between interval 6 day preceding and current row
        ) as pluie_7j_mm,
        sum(precipitation_mm) over (
            partition by code_departement order by jour
            range between interval 29 day preceding and current row
        ) as pluie_30j_mm,
        sum(evapotranspiration_mm) over (
            partition by code_departement order by jour
            range between interval 29 day preceding and current row
        ) as evapotranspiration_30j_mm,
        max(case when precipitation_mm >= {{ var('pluie_min_mm') }} then jour end) over (
            partition by code_departement order by jour
            range between unbounded preceding and current row
        ) as derniere_pluie
    from {{ ref('stg_meteo__jour') }}

),

feux as (

    select code_departement, date_acquisition as jour, count(*) as nb_mailles_jours
    from {{ ref('fct_mailles_jours') }}
    group by all

),

grands_feux as (

    select code_departement, date_debut as jour, count(*) as nb_departs_grands_feux
    from {{ ref('agg_episodes') }}
    where type_feu = 'végétation naturelle'
        {%- if pays() == 'australie' %}
        and nb_mailles_jours >= case
            when code_departement in ('{{ var("depart_australie_nord") | join("', '") }}')
                then {{ var('depart_australie_seuil_nord') }}
            else {{ var('depart_australie_seuil') }}
        end
        {%- else %}
        and est_grand_feu
        {%- endif %}
    group by all

)

select
    m.code_departement || '-' || strftime(m.jour, '%Y-%m-%d') as departement_jour_id,
    m.code_departement,
    d.code_region,
    m.jour,
    month(m.jour) as mois,
    m.temperature_max_c,
    m.precipitation_mm,
    m.vent_max_kmh,
    m.humidite_min_pct,
    m.evapotranspiration_mm,
    m.deficit_vapeur_max_kpa,
    round(m.pluie_7j_mm, 1) as pluie_7j_mm,
    round(m.pluie_30j_mm, 1) as pluie_30j_mm,
    round(m.evapotranspiration_30j_mm, 1) as evapotranspiration_30j_mm,
    round(m.pluie_30j_mm - m.evapotranspiration_30j_mm, 1) as bilan_hydrique_30j_mm,
    -- Null avant la première pluie connue (début des données) : on ne sait pas.
    m.jour - m.derniere_pluie as jours_sans_pluie,
    coalesce(f.nb_mailles_jours, 0) as nb_mailles_jours,
    coalesce(g.nb_departs_grands_feux, 0) as nb_departs_grands_feux,
    coalesce(g.nb_departs_grands_feux, 0) > 0 as est_depart_grand_feu
from meteo as m
left join {{ ref('dim_departements') }} as d using (code_departement)
left join feux as f using (code_departement, jour)
left join grands_feux as g using (code_departement, jour)

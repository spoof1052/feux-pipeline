-- Mailles-jours en feu (feux probables seulement), avant leur rattachement à un épisode.
--
-- Table à part, et non une simple étape de `fct_mailles_jours` : le regroupement en épisodes
-- relit ces lignes à chaque tour, et DuckDB est bien plus rapide sur une vraie table (il en
-- connaît la taille). Même raison pour `int_mailles_jours_voisines`.

{{ config(materialized='table') }}

with mailles_jours as (

    select
        strftime(date_acquisition, '%Y-%m-%d') || '_' || maille_id as maille_jour_id,
        maille_id,
        date_acquisition,
        cast(split_part(maille_id, '_', 1) as bigint) as ligne,
        cast(split_part(maille_id, '_', 2) as bigint) as colonne,
        -- Département et région de la maille : ceux de la majorité de ses détections (à égalité,
        -- le premier code, pour que deux calculs donnent le même résultat).
        mode(code_departement order by code_departement) as code_departement,
        mode(code_region order by code_departement) as code_region,
        avg(latitude) as latitude,
        avg(longitude) as longitude,
        count(*) as nb_detections,
        sum(frp_mw) as frp_total_mw
    from {{ ref('fct_detections') }}
    where est_feu_probable
    group by maille_id, date_acquisition

)

select
    *,
    -- Bloc : carré de `episode_voisinage_mailles` + 1 mailles de côté, un même jour. Toutes ses
    -- mailles sont voisines entre elles, donc du même épisode : on regroupe les blocs, bien
    -- moins nombreux. `floor`, car `//` arrondit vers zéro (faux autour du méridien 0).
    min(maille_jour_id) over (
        partition by
            date_acquisition,
            floor(ligne / ({{ var('episode_voisinage_mailles') }} + 1)),
            floor(colonne / ({{ var('episode_voisinage_mailles') }} + 1))
    ) as bloc_id
from mailles_jours

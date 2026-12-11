-- Couche métier : une ligne par maille-jour en feu (feux probables seulement), rattachée
-- à un épisode de feu.
--
-- Épisode : ensemble de mailles-jours qui se touchent dans l'espace et dans le temps. Deux
-- mailles-jours sont voisines si leurs mailles sont à au plus `episode_voisinage_mailles`
-- mailles l'une de l'autre (dans les deux directions) et leurs jours à au plus
-- `episode_ecart_jours` jours. Un épisode est une composante connexe de ce graphe : un feu
-- qui avance de 1 km par jour pendant une semaine forme un seul épisode, même si son premier
-- et son dernier jour sont à 7 km l'un de l'autre.
--
-- Calcul : requête récursive. On part de chaque maille-jour et on suit les voisins de proche
-- en proche ; `union` (et non `union all`) supprime les doublons, ce qui garantit l'arrêt.
-- L'identifiant d'un épisode est le plus petit identifiant de maille-jour qu'il contient
-- (date en tête, donc le premier jour de l'épisode) : il ne dépend que des données.
-- Coût : proportionnel à la somme des carrés des tailles d'épisodes, négligeable ici.

with recursive noeuds as (

    select
        strftime(date_acquisition, '%Y-%m-%d') || '_' || maille_id as maille_jour_id,
        maille_id,
        date_acquisition,
        cast(split_part(maille_id, '_', 1) as bigint) as ligne,
        cast(split_part(maille_id, '_', 2) as bigint) as colonne,
        -- Département et région de la maille : ceux de la majorité de ses détections.
        mode(code_departement) as code_departement,
        mode(code_region) as code_region,
        avg(latitude) as latitude,
        avg(longitude) as longitude,
        count(*) as nb_detections,
        sum(frp_mw) as frp_total_mw
    from {{ ref('fct_detections') }}
    where est_feu_probable
    group by maille_id, date_acquisition

),

aretes as (

    select a.maille_jour_id as depart, b.maille_jour_id as arrivee
    from noeuds as a
    inner join noeuds as b
        on b.date_acquisition between a.date_acquisition - {{ var('episode_ecart_jours') }}
            and a.date_acquisition + {{ var('episode_ecart_jours') }}
        and abs(b.ligne - a.ligne) <= {{ var('episode_voisinage_mailles') }}
        and abs(b.colonne - a.colonne) <= {{ var('episode_voisinage_mailles') }}
        and b.maille_jour_id <> a.maille_jour_id

),

atteints (maille_jour_id, atteint) as (

    select maille_jour_id, maille_jour_id from noeuds
    union
    select atteints.maille_jour_id, aretes.arrivee
    from atteints
    inner join aretes on aretes.depart = atteints.atteint

),

episodes as (

    select maille_jour_id, min(atteint) as episode_id
    from atteints
    group by maille_jour_id

)

select
    n.maille_jour_id,
    e.episode_id,
    n.maille_id,
    n.date_acquisition,
    n.code_departement,
    n.code_region,
    n.latitude,
    n.longitude,
    n.nb_detections,
    n.frp_total_mw
from noeuds as n
inner join episodes as e using (maille_jour_id)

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
-- Calcul : propagation d'étiquettes, par requête récursive. Chaque maille-jour porte au départ
-- son propre identifiant ; à chaque tour, une maille-jour prend le plus petit identifiant de
-- ses voisines s'il est plus petit que le sien. Quand plus rien ne change, toutes les
-- mailles-jours d'un épisode portent le plus petit identifiant de l'épisode (date en tête,
-- donc son premier jour) : il ne dépend que des données.
-- `using key` (DuckDB 1.3+) garde une seule ligne par maille-jour et ne fait repartir à
-- chaque tour que les étiquettes qui viennent de changer. Le nombre de tours est le
-- « diamètre » du plus grand épisode, pas sa taille : sur 25 ans d'historique, l'ancienne
-- version (suivre tous les chemins, coût en carré de la taille des épisodes) ne passait plus.
-- Mesuré sur 227 000 mailles-jours synthétiques, dont 40 épisodes de ~1 800 : 2 secondes.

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

etiquettes (maille_jour_id, episode_id) using key (maille_jour_id) as (

    select maille_jour_id, maille_jour_id from noeuds
    union
    -- `etiquettes` : les mailles-jours dont l'étiquette vient de changer ;
    -- `recurring.etiquettes` : l'étiquette actuelle de toutes les mailles-jours.
    select a.arrivee, min(e.episode_id)
    from etiquettes as e
    inner join aretes as a on a.depart = e.maille_jour_id
    inner join recurring.etiquettes as actuelle on actuelle.maille_jour_id = a.arrivee
    group by a.arrivee
    having min(e.episode_id) < min(actuelle.episode_id)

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
inner join etiquettes as e using (maille_jour_id)

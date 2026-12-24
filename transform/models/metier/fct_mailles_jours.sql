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
-- Calcul : propagation d'étiquettes, par requête récursive, entre les blocs voisins de
-- `int_mailles_jours_voisines`. Chaque bloc porte au départ son propre identifiant. À chaque
-- tour, il prend la plus petite étiquette parmi celles de ses voisins et la transmet aussi au
-- bloc dont il portait le nom : les étiquettes avancent par sauts, et non d'un bloc par tour.
-- Quand plus rien ne change, tous les blocs d'un épisode portent le plus petit identifiant de
-- l'épisode (date en tête, donc son premier jour) : il ne dépend que des données.
-- Sur un an d'Australie, où les feux de savane s'enchaînent pendant des mois, 11 tours
-- suffisent ; avancer d'un bloc par tour ne finissait pas en 4 minutes.

with recursive tours as (

    select distinct bloc_id, bloc_id as episode_id, 0 as tour, true as change
    from {{ ref('int_mailles_jours') }}

    union all

    (
        with sauts as (
            -- `suivante` : l'étiquette du bloc dont on porte le nom.
            select t.bloc_id, t.episode_id, t.tour, n.episode_id as suivante
            from tours as t
            inner join tours as n on n.bloc_id = t.episode_id
            where (select bool_or(change) from tours)
        ),

        voisins as (
            select s.bloc_id, any_value(s.episode_id) as episode_id, min(a.suivante) as etiquette
            from {{ ref('int_mailles_jours_voisines') }} as v
            inner join sauts as s on s.bloc_id = v.depart
            inner join sauts as a on a.bloc_id = v.arrivee
            group by s.bloc_id
        ),

        propositions as (
            select bloc_id, etiquette from voisins
            union all
            select episode_id, etiquette from voisins
            union all
            select bloc_id, suivante from sauts
        )

        select
            s.bloc_id,
            min(p.etiquette) as episode_id,
            any_value(s.tour) + 1 as tour,
            min(p.etiquette) <> any_value(s.episode_id) as change
        from sauts as s
        inner join propositions as p using (bloc_id)
        group by s.bloc_id
    )

),

etiquettes as (

    select bloc_id, episode_id from tours
    where tour = (select max(tour) from tours)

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
from {{ ref('int_mailles_jours') }} as n
inner join etiquettes as e using (bloc_id)

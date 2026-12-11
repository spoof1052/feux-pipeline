-- Couche métier : une ligne par épisode de feu (voir fct_mailles_jours pour la définition).
-- Sert à colorer la carte par épisode et à nommer les plus grands (« Aude, juillet 2026 »).

with par_episode as (

    select
        episode_id,
        min(date_acquisition) as date_debut,
        max(date_acquisition) as date_fin,
        count(distinct date_acquisition) as nb_jours,
        count(distinct maille_id) as nb_mailles,
        count(*) as nb_mailles_jours,
        sum(nb_detections) as nb_detections,
        sum(frp_total_mw) as frp_total_mw,
        avg(latitude) as latitude,
        avg(longitude) as longitude,
        -- Département principal : celui qui compte le plus de mailles-jours de l'épisode.
        mode(code_departement) as code_departement
    from {{ ref('fct_mailles_jours') }}
    group by episode_id

),

nommes as (

    select
        p.*,
        d.nom_departement,
        d.code_region,
        d.nom_departement || ', '
        || [
            'janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août',
            'septembre', 'octobre', 'novembre', 'décembre'
        ][month(p.date_debut)]
        || ' ' || year(p.date_debut) as libelle
    from par_episode as p
    left join {{ ref('dim_departements') }} as d using (code_departement)

)

select
    *,
    -- 1 = le plus grand épisode (en mailles-jours, puis en détections).
    row_number() over (
        order by nb_mailles_jours desc, nb_detections desc, episode_id
    ) as rang
from nommes

-- Couche métier : une ligne par épisode de feu (voir fct_mailles_jours pour la définition).
-- Sert à colorer la carte par épisode et à nommer les plus grands (« Aude, juillet 2026 »).
-- L'occupation du sol (Corine Land Cover) classe chaque épisode en feu de végétation
-- naturelle, feu agricole ou autre : la BDIFF ne recense que les premiers.

with par_episode as (

    select
        episode_id,
        min(date_acquisition) as date_debut,
        max(date_acquisition) as date_fin,
        count(distinct m.date_acquisition) as nb_jours,
        count(distinct maille_id) as nb_mailles,
        count(*) as nb_mailles_jours,
        sum(nb_detections) as nb_detections,
        sum(frp_total_mw) as frp_total_mw,
        avg(latitude) as latitude,
        avg(longitude) as longitude,
        -- Département principal : celui qui compte le plus de mailles-jours de l'épisode.
        mode(m.code_departement) as code_departement,
        -- Moyenne sur les mailles-jours ; NULL hors de la couche CLC (outre-mer).
        avg(c.part_vegetation_naturelle) as part_vegetation_naturelle,
        avg(c.part_agricole) as part_agricole
    from {{ ref('fct_mailles_jours') }} as m
    left join {{ ref('stg_clc__mailles') }} as c using (maille_id)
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
        || ' ' || year(p.date_debut) as libelle,
        case
            when p.part_vegetation_naturelle is null then null
            when p.part_vegetation_naturelle >= {{ var('vegetation_naturelle_min_part') }}
                then 'végétation naturelle'
            when p.part_agricole >= {{ var('vegetation_naturelle_min_part') }} then 'agricole'
            else 'mixte ou autre'
        end as type_feu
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

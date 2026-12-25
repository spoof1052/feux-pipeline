-- Couche métier : une ligne par épisode de feu (voir fct_mailles_jours pour la définition).
-- Sert à colorer la carte par épisode et à nommer les plus grands (« Aude, juillet 2026 »).
-- L'occupation du sol (Corine Land Cover) classe chaque épisode en feu de végétation
-- naturelle, écobuage, feu agricole ou autre : la BDIFF ne recense que les premiers.
--
-- Écobuage : feu de végétation naturelle qui démarre hors saison (`ecobuage_mois`, de novembre
-- à avril) avec au moins `ecobuage_min_part_lande` de lande (pelouses, landes, maquis). C'est
-- le brûlage pastoral des estives et des landes, autorisé en fin d'hiver (Pyrénées, Massif
-- central, Cévennes, Corse) : il fait le pic de février-mars du sud-ouest. Au Pays basque, la
-- lande y est mêlée de bois (CLC y voit surtout de la forêt) : d'où une part minimale plutôt
-- qu'une lande dominante. Les feux d'hiver en pleine forêt (Landes, Limousin) restent des
-- feux de végétation.
--
-- Brûlage isolé : feu non agricole d'une seule maille-jour qui démarre hors saison estivale
-- (`brulage_isole_mois`). Déchets verts, rémanents : la BDIFF ne les recense pas, et ils
-- faisaient d'avril un mois aussi chargé que juillet sur la carte de chaleur.
--
-- Grand feu : la taille en mailles-jours dépend des satellites qui passent (VIIRS, depuis
-- 2012, voit des mailles que MODIS ne voit pas, et chaque nouveau VIIRS en ajoute). Pour une
-- série homogène dans le temps, on ne compte que les mailles-jours vues par UN satellite de
-- référence, choisi selon la date de début de l'épisode, avec un seuil calibré pour donner
-- autant de grands feux que MODIS sur les années où les deux tournent (`grand_feu_capteurs`).

{%- set liste = 'grand_feu_capteurs_australie' if pays() == 'australie' else 'grand_feu_capteurs' %}
{%- set capteurs = var(liste) | sort(attribute='depuis', reverse=true) %}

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
        -- Département principal : celui qui compte le plus de mailles-jours de l'épisode ;
        -- à égalité, le premier code (sinon le nom du feu changeait d'un jour à l'autre).
        mode(m.code_departement order by m.code_departement) as code_departement,
        -- Moyenne sur les mailles-jours ; NULL hors de la couche CLC (outre-mer). Arrondie : l'ordre
        -- des additions ne doit pas faire passer un épisode d'un côté à l'autre d'un seuil.
        round(avg(c.part_vegetation_naturelle), 6) as part_vegetation_naturelle,
        round(avg(c.part_agricole), 6) as part_agricole,
        round(avg(c.part_lande), 6) as part_lande,
        round(avg(c.part_foret), 6) as part_foret
    from {{ ref('fct_mailles_jours') }} as m
    left join {{ ref('stg_clc__mailles') }} as c using (maille_id)
    group by episode_id

),

-- Capteur de chaque maille-jour : MODIS (Terra et Aqua ensemble) ou le satellite VIIRS.
capteurs_mailles_jours as (

    select distinct
        m.episode_id,
        m.maille_id,
        m.date_acquisition,
        case when d.instrument = 'MODIS' then 'MODIS' else d.plateforme end as capteur
    from {{ ref('fct_mailles_jours') }} as m
    inner join {{ ref('fct_detections') }} as d using (maille_id, date_acquisition)
    where d.est_feu_probable

),

reference as (

    select
        episode_id,
        case
            {%- for c in capteurs %}
            when date_debut >= date '{{ c.depuis }}' then '{{ c.capteur }}'
            {%- endfor %}
        end as capteur_reference,
        case
            {%- for c in capteurs %}
            when date_debut >= date '{{ c.depuis }}' then {{ c.min_mailles_jours }}
            {%- endfor %}
        end as seuil_grand_feu
    from par_episode

),

taille_reference as (

    select
        r.episode_id,
        r.capteur_reference,
        count(c.capteur) as nb_mailles_jours_reference,
        coalesce(count(c.capteur) >= r.seuil_grand_feu, false) as est_grand_feu
    from reference as r
    left join capteurs_mailles_jours as c
        on c.episode_id = r.episode_id and c.capteur = r.capteur_reference
    group by r.episode_id, r.capteur_reference, r.seuil_grand_feu

),

nommes as (

    select
        p.*,
        t.capteur_reference,
        t.nb_mailles_jours_reference,
        t.est_grand_feu,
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
            {%- if pays() != 'australie' %}{# pratiques et mois français #}
            when p.part_vegetation_naturelle >= {{ var('vegetation_naturelle_min_part') }}
                and month(p.date_debut) in ({{ var('ecobuage_mois') | join(', ') }})
                and p.part_lande >= {{ var('ecobuage_min_part_lande') }}
                then 'écobuage'
            when p.nb_mailles_jours = 1
                and month(p.date_debut) in ({{ var('brulage_isole_mois') | join(', ') }})
                and p.part_agricole < {{ var('vegetation_naturelle_min_part') }}
                then 'brûlage isolé'
            {%- endif %}
            when p.part_vegetation_naturelle >= {{ var('vegetation_naturelle_min_part') }}
                then 'végétation naturelle'
            when p.part_agricole >= {{ var('vegetation_naturelle_min_part') }} then 'agricole'
            else 'mixte ou autre'
        end as type_feu
    from par_episode as p
    left join {{ ref('dim_departements') }} as d using (code_departement)
    left join taille_reference as t using (episode_id)

)

select
    *,
    -- 1 = le plus grand épisode (en mailles-jours, puis en détections).
    row_number() over (
        order by nb_mailles_jours desc, nb_detections desc, episode_id
    ) as rang
from nommes

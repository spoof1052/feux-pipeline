-- Couche nettoyée, étape 4 : repérer les sources de chaleur qui ne sont pas des feux.
--
-- Un point chaud n'est pas toujours un feu de végétation : hauts-fourneaux, raffineries,
-- torchères, centrales... chauffent au même endroit toute l'année. Deux règles :
--
-- 1. Statistique : une maille vue chaude au moins `site_persistant_min_jours` jours distincts,
--    répartis sur au moins `site_persistant_min_etendue_jours` jours. Un vrai feu ne brûle
--    pas le même kilomètre carré à plusieurs reprises sur des semaines. Il faut un mois
--    d'historique pour qu'elle se déclenche.
-- 2. Registre : une maille à moins de `site_industriel_distance_km` km d'un établissement du
--    Registre des émissions polluantes (IREP), quand les environs de cet établissement ont été
--    vus chauds au moins `site_industriel_min_jours` jours différents. Elle repère une aciérie
--    dès ses premiers jours, sans écarter un feu isolé près d'un établissement calme.
--
-- Les deux règles s'appliquent **année par année** (étape 9). Sur 25 ans d'historique, une
-- parcelle écobuée chaque hiver, ou une prairie brûlée près d'un élevage du registre, finirait
-- par dépasser les seuils et toutes ses détections seraient écartées. Un site industriel,
-- lui, chauffe toute l'année : il dépasse les seuils chaque année.
--
-- Exception pour la règle du registre : une maille reconnue l'année précédente le reste cette
-- année. Sinon, chaque 1er janvier, les usines repartaient de zéro et passaient pour des feux
-- jusqu'à leur deuxième jour de chauffe. Le report ne se propage pas : il part toujours du
-- verdict propre à l'année précédente.
--
-- Recalculé en entier à chaque fois : chaque nouvelle journée peut changer le verdict
-- d'une maille (et donc de ses autres détections de l'année). Une ligne par maille et par année.

{{ config(materialized='table') }}

with detections as (

    select maille_id, date_acquisition, year(date_acquisition) as annee, latitude, longitude,
        code_departement
    from {{ ref('int_detections_retenues') }}

),

par_maille as (

    select
        maille_id,
        annee,
        count(*) as nb_detections,
        count(distinct date_acquisition) as nb_jours_distincts,
        min(date_acquisition) as premiere_detection,
        max(date_acquisition) as derniere_detection,
        avg(latitude) as latitude_moyenne,
        avg(longitude) as longitude_moyenne,
        any_value(code_departement) as code_departement
    from detections
    group by maille_id, annee

),

-- Position de chaque maille, toutes années confondues : la recherche des établissements
-- proches ne se fait qu'une fois par maille.
positions as (

    select maille_id, avg(latitude) as latitude_moyenne, avg(longitude) as longitude_moyenne
    from detections
    group by maille_id

),

-- Couples (maille, établissement) à moins de `site_industriel_distance_km` km (distance
-- approchée, largement assez précise à cette échelle). Le filtre sur la latitude évite de
-- comparer chaque maille à tous les établissements de France.
paires as (

    select m.maille_id, s.site_id, s.nom, d.distance_km
    from positions as m
    inner join {{ ref('stg_ref__sites_industriels') }} as s
        on abs(s.latitude - m.latitude_moyenne) < 0.05
    cross join lateral (
        select sqrt(
            pow((s.latitude - m.latitude_moyenne) * 111.32, 2)
            + pow(
                (s.longitude - m.longitude_moyenne)
                * 111.32 * cos(radians(m.latitude_moyenne)),
                2
            )
        ) as distance_km
    ) as d
    where d.distance_km <= {{ var('site_industriel_distance_km') }}

),

-- Une grande usine couvre plusieurs mailles, et chaque jour la chaleur peut tomber dans une
-- maille différente (Dunkerque, Fos). On compte donc les jours d'activité **autour de
-- l'établissement**, toutes mailles proches confondues, et pas maille par maille.
jours_par_site as (

    select p.site_id, d.annee, count(distinct d.date_acquisition) as nb_jours_site
    from paires as p
    inner join detections as d using (maille_id)
    group by p.site_id, d.annee

),

proches as (

    select
        p.maille_id,
        j.annee,
        arg_min(p.nom, (p.distance_km, p.nom)) as site_industriel_proche,
        min(p.distance_km) as distance_site_industriel_km,
        max(j.nb_jours_site) as nb_jours_site_industriel
    from paires as p
    inner join jours_par_site as j using (site_id)
    group by p.maille_id, j.annee

),

verdicts as (

    select
        m.maille_id || '-' || m.annee as maille_annee_id,
        m.*,
        date_diff('day', m.premiere_detection, m.derniere_detection) as etendue_jours,
        p.site_industriel_proche,
        round(p.distance_site_industriel_km, 2) as distance_site_industriel_km,
        m.nb_jours_distincts >= {{ var('site_persistant_min_jours') }}
            and date_diff('day', m.premiere_detection, m.derniere_detection)
                >= {{ var('site_persistant_min_etendue_jours') }}
            as est_persistant_statistique,
        p.nb_jours_site_industriel,
        coalesce(
            p.nb_jours_site_industriel >= {{ var('site_industriel_min_jours') }}, false
        ) as est_site_industriel
    from par_maille as m
    left join proches as p using (maille_id, annee)

)

select
    v.* replace (
        v.est_site_industriel or coalesce(precedente.est_site_industriel, false)
        as est_site_industriel
    ),
    v.est_persistant_statistique
        or v.est_site_industriel
        or coalesce(precedente.est_site_industriel, false) as est_site_persistant
from verdicts as v
left join verdicts as precedente
    on precedente.maille_id = v.maille_id and precedente.annee = v.annee - 1

-- Australie : chaque feu déclaré d'au moins 10 ha, et ce que NOAA-20 en a vu.
--
-- Contours réunis par Geoscience Australia. Sont retirés : le Territoire du Nord et les relevés
-- faits par satellite (les comparer à un satellite serait circulaire), et les dates au
-- 1er janvier, souvent mises par défaut. Les morceaux d'un même identifiant forment un seul feu
-- si leurs dates se suivent à moins de 60 jours : un même numéro sert parfois à plusieurs feux
-- (« 999 » en Australie-Occidentale). Les morceaux de surface nulle ne servent qu'à la date ;
-- quand deux feux du même jour se recouvrent pour plus de moitié, seul le plus grand reste.
--
-- Un feu est « vu » si une détection tombe dans son contour, ou à moins de
-- `declares_au_marge_deg` (la taille d'un pixel), entre `bdiff_jours_avant` jour(s) avant son
-- départ et `bdiff_jours_apres` jours après. Comme en France, les détections écartées comme
-- « site industriel » ou « source de chaleur persistante » comptent.
--
-- `est_vu_hasard` : le même calcul un an plus tôt (ou plus tard, si l'année d'avant n'est pas
-- collectée). Ces détections n'ont aucun rapport avec le feu : c'est le taux dû au hasard.

{{ config(materialized='table', enabled=(pays() == 'australie')) }}

{% set avant, apres, marge = var('bdiff_jours_avant'), var('bdiff_jours_apres'), var('declares_au_marge_deg') %}

with morceaux as (

    select
        etat,
        coalesce(nullif(fire_id, '0'), 'sans-' || couche || '-' || objectid) as identifiant,
        nom,
        date_depart,
        surface_ha,
        methode_releve,
        ST_MakeValid(ST_GeomFromGeoJSON(geometrie_geojson)) as geometrie
    from {{ source('feux_declares_au', 'feux_declares_au') }}
    where geometrie_geojson is not null
        and surface_ha >= 0
        and etat <> 'NT'
        and coalesce(methode_releve, '') not in ('Sentinel', 'Landsat', 'MODIS', 'NOAA AVHRR')
        and not (month(date_depart) = 1 and day(date_depart) = 1)
    -- Le même contour, recopié sous une autre date : on garde la première.
    qualify row_number() over (
        partition by etat, identifiant, geometrie_geojson order by date_depart, objectid
    ) = 1

),

dates as (

    -- Un nouveau feu commence quand plus de 60 jours séparent deux morceaux.
    select *, coalesce(date_depart - lag(date_depart) over (
        partition by etat, identifiant order by date_depart
    ) > 60, false) as est_nouveau
    from morceaux

),

numerotes as (

    select *, sum(est_nouveau::integer) over (
        partition by etat, identifiant order by date_depart
    ) as numero
    from dates

),

feux as (

    select
        etat || '-' || identifiant || case when numero > 0 then '-' || numero else '' end
            as feu_id,
        etat,
        arg_max(nom, (surface_ha, nom)) as nom,
        min(date_depart) as date_depart,
        sum(surface_ha) as surface_ha,
        bool_and(coalesce(
            methode_releve in (
                'Ground intelligence GPS', 'Ground intelligence', 'Air intelligence GPS',
                'Aerial photography', 'Linescanner'
            ), false
        )) as est_releve_terrain,
        ST_Union_Agg(geometrie) as geometrie
    from numerotes
    group by etat, identifiant, numero
    having sum(surface_ha) >= 10

),

emprises as (

    select
        *,
        ST_XMin(geometrie) as ouest, ST_XMax(geometrie) as est,
        ST_YMin(geometrie) as sud, ST_YMax(geometrie) as nord
    from feux

),

doublons as (

    select distinct petit.feu_id
    from emprises as petit
    inner join emprises as grand
        on grand.date_depart = petit.date_depart
        and (grand.surface_ha, grand.feu_id) > (petit.surface_ha, petit.feu_id)
        and grand.ouest <= petit.est and petit.ouest <= grand.est
        and grand.sud <= petit.nord and petit.sud <= grand.nord
    where ST_Area(ST_Intersection(grand.geometrie, petit.geometrie))
        > 0.5 * ST_Area(petit.geometrie)

),

couverts as (

    select jour from ({{ jours_couverts(observes=true) }}) as j

),

-- Une ligne par feu et par jour de sa fenêtre, à sa date et aux deux dates témoins.
jours as (

    select f.feu_id, f.date_depart, d.decalage, f.date_depart + d.decalage + j.ecart as jour
    from emprises as f
    cross join (select unnest([0, -365, 365]) as decalage) as d
    cross join (select unnest(range(-{{ avant }}, {{ apres }} + 1))::integer as ecart) as j
    where f.feu_id not in (select feu_id from doublons)

),

fenetres as (

    select feu_id, decalage
    from jours
    inner join couverts using (jour)
    group by feu_id, decalage
    having count(*) = {{ avant }} + {{ apres }} + 1

),

-- La date témoin : un an avant si elle est collectée, sinon un an après.
temoins as (

    select feu_id, min(decalage) as decalage from fenetres where decalage <> 0 group by feu_id

),

retenues as (

    select feu_id, decalage from fenetres where decalage = 0
    union all
    select feu_id, decalage from temoins

),

vues as (

    select j.feu_id, j.decalage = 0 as est_reel, count(*) as nb_detections,
        min(j.jour - j.date_depart) as delai_jours
    from jours as j
    inner join retenues using (feu_id, decalage)
    inner join emprises as f using (feu_id)
    inner join {{ ref('fct_detections') }} as d
        on d.date_acquisition = j.jour
        and d.longitude between f.ouest - {{ marge }} and f.est + {{ marge }}
        and d.latitude between f.sud - {{ marge }} and f.nord + {{ marge }}
        and ST_DWithin(f.geometrie, ST_Point(d.longitude, d.latitude), {{ marge }})
    where d.est_feu_probable
        or d.motif_exclusion in ('site industriel', 'source de chaleur persistante')
    group by all

)

select
    f.feu_id,
    f.etat as code_region,
    f.nom,
    f.date_depart,
    year(f.date_depart) as annee,
    round(f.surface_ha, 1) as surface_ha,
    case
        when f.surface_ha < 50 then 1
        when f.surface_ha < 100 then 2
        when f.surface_ha < 500 then 3
        when f.surface_ha < 1000 then 4
        else 5
    end as ordre_classe_surface,
    f.est_releve_terrain,
    coalesce(v.nb_detections, 0) as nb_detections,
    v.nb_detections is not null as est_vu,
    v.delai_jours as delai_detection_jours,
    case when t.feu_id is not null then h.nb_detections is not null end as est_vu_hasard
from emprises as f
inner join fenetres as r on r.feu_id = f.feu_id and r.decalage = 0
left join vues as v on v.feu_id = f.feu_id and v.est_reel
left join vues as h on h.feu_id = f.feu_id and not h.est_reel
left join temoins as t on t.feu_id = f.feu_id

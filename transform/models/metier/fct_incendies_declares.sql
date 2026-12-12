-- Table de faits : chaque feu de forêt déclaré (BDIFF), et ce que les satellites en ont vu.
--
-- Un feu déclaré est « vu » si au moins une détection satellite tombe dans sa commune, ou
-- à moins de `bdiff_distance_km` de sa limite, entre `bdiff_jours_avant` jour(s) avant la
-- date d'alerte et `bdiff_jours_apres` jours après. La BDIFF ne donne que la commune : on ne
-- peut pas faire plus précis. La fenêtre de dates couvre aussi le décalage entre l'heure
-- locale de l'alerte et la date UTC des détections.
--
-- Les détections comptées sont les feux probables, plus celles écartées des cartes comme
-- « site industriel » ou « source de chaleur persistante » : près d'une usine ou d'un site
-- souvent chaud, un vrai feu déclaré le même jour est plus probable qu'une coïncidence
-- (Rognac, 2016). Testé sur les 282 feux de 100 ha et plus : 240 vus au lieu de 232, pour un
-- taux de hasard qui passe de 2,3 à 4,3 %. Les détections de confiance faible restent exclues.
--
-- Seconde source : les surfaces brûlées cartographiées par EFFIS (depuis 2016 en France). Un
-- feu déclaré est aussi « vu » si un contour EFFIS est à moins de `bdiff_distance_km` de sa
-- commune, et si la période où ce contour a grandi croise la même fenêtre de dates. Testé sur
-- les mêmes 282 feux : 244 vus au lieu de 240, sans hausse du taux de hasard.

with incendies as (

    select
        i.*,
        c.code_commune is not null as commune_trouvee,
        -- La zone interrogée chez FIRMS est la métropole (Corse comprise) : un feu d'outre-mer
        -- ne peut pas être vu, il ne doit pas compter comme « manqué ».
        length(i.code_departement) = 2 as est_metropole,
        c.geometrie_l93,
        c.longitude_min, c.longitude_max, c.latitude_min, c.latitude_max
    from {{ ref('stg_bdiff__incendies') }} as i
    left join {{ ref('stg_ref__communes') }} as c on c.code_commune = i.code_insee

),

detections as (

    select detection_id, date_acquisition, latitude, longitude, instrument, est_feu_probable
    from {{ ref('fct_detections') }}
    where est_feu_probable
        or motif_exclusion in ('site industriel', 'source de chaleur persistante')

),

appariements as (

    select
        i.incendie_id,
        d.detection_id,
        d.instrument,
        d.date_acquisition,
        d.est_feu_probable
    from incendies as i
    join detections as d
        on i.commune_trouvee
        and i.est_metropole
        and d.date_acquisition between i.date_alerte - {{ var('bdiff_jours_avant') }}
            and i.date_alerte + {{ var('bdiff_jours_apres') }}
        -- Préfiltre en degrés (0,03° > 2 km dans les deux sens en France), distance exacte ensuite.
        and d.longitude between i.longitude_min - 0.03 and i.longitude_max + 0.03
        and d.latitude between i.latitude_min - 0.03 and i.latitude_max + 0.03
        and ST_DWithin(
            i.geometrie_l93,
            ST_Transform(
                ST_Point(d.longitude, d.latitude), 'EPSG:4326', 'EPSG:2154', always_xy := true
            ),
            {{ var('bdiff_distance_km') }} * 1000
        )

),

appariements_effis as (

    select
        i.incendie_id,
        e.surface_id,
        e.surface_ha
    from incendies as i
    join {{ ref('stg_effis__surfaces_brulees') }} as e
        on i.commune_trouvee
        and i.est_metropole
        and e.date_debut <= i.date_alerte + {{ var('bdiff_jours_apres') }}
        and e.date_fin >= i.date_alerte - {{ var('bdiff_jours_avant') }}
        -- Même préfiltre en degrés que pour les détections, distance exacte ensuite.
        and e.longitude_max >= i.longitude_min - 0.03
        and e.longitude_min <= i.longitude_max + 0.03
        and e.latitude_max >= i.latitude_min - 0.03
        and e.latitude_min <= i.latitude_max + 0.03
        and ST_DWithin(i.geometrie_l93, e.geometrie_l93, {{ var('bdiff_distance_km') }} * 1000)

),

par_incendie_effis as (

    select
        incendie_id,
        count(*) as nb_surfaces_effis,
        max(surface_ha) as surface_effis_max_ha
    from appariements_effis
    group by incendie_id

),

par_incendie as (

    select
        incendie_id,
        count(*) as nb_detections,
        count(*) filter (where instrument = 'MODIS') as nb_detections_modis,
        count(*) filter (where instrument = 'VIIRS') as nb_detections_viirs,
        count(*) filter (where not est_feu_probable) as nb_detections_ecartees,
        min(date_acquisition) as premiere_detection_le
    from appariements
    group by incendie_id

)

select
    i.incendie_id,
    i.annee,
    i.numero,
    i.code_departement,
    dep.code_region,
    i.code_insee,
    i.nom_commune,
    i.alerte_le,
    i.date_alerte,
    i.surface_ha,
    i.surface_foret_ha,
    i.classe_surface,
    i.ordre_classe_surface,
    i.precision_surfaces,
    i.nature,
    i.commune_trouvee,
    i.est_metropole,
    -- VIIRS n'existe que depuis le 20 janvier 2012 (archive Suomi NPP).
    i.date_alerte >= date '2012-01-20' as viirs_disponible,
    coalesce(p.nb_detections, 0) as nb_detections,
    coalesce(p.nb_detections_modis, 0) as nb_detections_modis,
    coalesce(p.nb_detections_viirs, 0) as nb_detections_viirs,
    coalesce(p.nb_detections_ecartees, 0) as nb_detections_ecartees,
    coalesce(p.nb_detections, 0) > 0 or coalesce(pe.nb_surfaces_effis, 0) > 0 as est_vu,
    coalesce(p.nb_detections, 0) > 0 as est_vu_firms,
    -- EFFIS ne couvre la France que depuis 2016.
    i.date_alerte >= date '2016-01-01' as effis_disponible,
    coalesce(pe.nb_surfaces_effis, 0) as nb_surfaces_effis,
    coalesce(pe.nb_surfaces_effis, 0) > 0 as est_vu_effis,
    round(pe.surface_effis_max_ha, 1) as surface_effis_max_ha,
    coalesce(p.nb_detections_modis, 0) > 0 as est_vu_modis,
    coalesce(p.nb_detections_viirs, 0) > 0 as est_vu_viirs,
    p.premiere_detection_le,
    p.premiere_detection_le - i.date_alerte as delai_detection_jours
from incendies as i
left join par_incendie as p using (incendie_id)
left join par_incendie_effis as pe using (incendie_id)
left join {{ ref('dim_departements') }} as dep on dep.code_departement = i.code_departement

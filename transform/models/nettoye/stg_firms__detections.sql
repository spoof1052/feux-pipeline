-- Couche nettoyée, étape 1 : typer et harmoniser les détections MODIS et VIIRS.
-- Aucune ligne n'est supprimée ici : on rend les données lisibles, on ne les juge pas.
-- Les valeurs illisibles deviennent NULL (try_cast) ; les tests de qualité les repéreront.

with source as (

    select * from {{ source('firms', 'firms_detections') }}

),

types as (

    select
        md5(concat_ws('|', source, latitude, longitude, acq_date, acq_time, satellite))
            as detection_id,
        source as produit_firms,

        try_cast(latitude as double) as latitude,
        try_cast(longitude as double) as longitude,

        try_cast(acq_date as date) as date_acquisition,
        -- acq_time arrive en HHMM, parfois sans les zéros de tête (« 42 » = 00:42).
        try_strptime(acq_date || ' ' || lpad(trim(acq_time), 4, '0'), '%Y-%m-%d %H%M')
            as acquis_le_utc,

        -- Le capteur se déduit du produit demandé, plus fiable que la colonne satellite
        -- dont le codage varie d'un produit à l'autre.
        case
            when source like 'VIIRS%' then 'VIIRS'
            when source like 'MODIS%' then 'MODIS'
            when source like 'LANDSAT%' then 'LANDSAT'
        end as instrument,
        case
            when source like 'VIIRS_NOAA20%' then 'NOAA-20'
            when source like 'VIIRS_NOAA21%' then 'NOAA-21'
            when source like 'VIIRS_SNPP%' then 'Suomi NPP'
            when source like 'MODIS%' and upper(satellite) in ('T', 'TERRA') then 'Terra'
            when source like 'MODIS%' and upper(satellite) in ('A', 'AQUA') then 'Aqua'
            else satellite
        end as plateforme,

        confidence as confiance_brute,
        -- Harmonisation sur trois classes, selon le guide utilisateur FIRMS :
        -- VIIRS publie l / n / h ; MODIS un pourcentage (0-29 faible, 30-79 nominale, 80+ haute).
        case
            when source like 'MODIS%' then
                case
                    when try_cast(confidence as integer) < 30 then 'faible'
                    when try_cast(confidence as integer) < 80 then 'nominale'
                    when try_cast(confidence as integer) <= 100 then 'haute'
                end
            else
                case lower(left(trim(confidence), 1))
                    when 'l' then 'faible'
                    when 'n' then 'nominale'
                    when 'h' then 'haute'
                end
        end as classe_confiance,

        -- Même grandeur physique, canal différent selon le capteur.
        coalesce(try_cast(bright_ti4 as double), try_cast(brightness as double))
            as temperature_brillance_k,
        coalesce(try_cast(bright_ti5 as double), try_cast(bright_t31 as double))
            as temperature_fond_k,
        try_cast(frp as double) as frp_mw,
        try_cast(scan as double) as taille_pixel_scan_km,
        try_cast(track as double) as taille_pixel_trace_km,

        case upper(trim(daynight))
            when 'D' then true
            when 'N' then false
        end as est_de_jour,
        version as version_algorithme,
        coalesce(version like '%NRT', source like '%_NRT') as est_quasi_temps_reel,

        run_id,
        landing_file as fichier_depot,
        ingested_at as ingere_le

    from source

)

select * from types

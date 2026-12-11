-- Couche nettoyée, étape 3 : une seule version de chaque détection.
--
-- FIRMS publie la même détection deux fois : en quasi temps réel (NRT), puis dans l'archive
-- retraitée (SP, « standard processing »), plusieurs mois plus tard. Les deux versions ne
-- sont pas identiques au pixel près (étalonnage, géolocalisation retraités) : on ne peut pas
-- les apparier ligne à ligne. On choisit donc par satellite et par jour : si l'archive SP de
-- ce satellite a été chargée pour ce jour, on garde l'archive et on écarte le NRT ; sinon,
-- on garde le NRT.
--
-- « Chargée pour ce jour » se lit dans meta.ingestion_windows (fenêtres réussies), pas dans
-- les détections : un jour d'archive sans aucun feu doit aussi remplacer le NRT.
--
-- Vue : la règle s'applique à tout l'historique à chaque lecture, même si l'archive arrive
-- après le NRT (int_detections_localisees, incrémental, garde les deux versions).

with jours_archive as (

    select distinct
        -- Famille de produit : VIIRS_NOAA20_SP -> VIIRS_NOAA20 (même satellite que le NRT).
        regexp_replace(source, '_SP$', '') as famille,
        cast(unnest(generate_series(window_start, window_end, interval 1 day)) as date) as jour
    from {{ source('meta', 'ingestion_windows') }}
    where status = 'success' and source like '%\_SP' escape '\'

)

select d.*
from {{ ref('int_detections_localisees') }} as d
left join jours_archive as a
    on a.famille = regexp_replace(d.produit_firms, '_NRT$', '')
    and a.jour = d.date_acquisition
where not d.produit_firms like '%\_NRT' escape '\' or a.jour is null

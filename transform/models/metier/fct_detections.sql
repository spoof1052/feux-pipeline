-- Couche métier : une ligne par détection située en France, qualifiée.
--
-- On ne supprime pas les détections douteuses, on les signale (est_feu_probable et
-- motif_exclusion). Les agrégats filtrent ; une analyse future peut choisir d'autres règles
-- sans retoucher l'ingestion. C'est la table de base pour toute analyse fine (cartes, etc.).

with detections as (

    select * from {{ ref('int_detections_retenues') }}
    where est_en_france

),

sites as (

    select maille_id, annee, est_site_persistant, est_site_industriel, site_industriel_proche
    from {{ ref('int_sites_persistants') }}

),

qualifiees as (

    select
        d.detection_id,
        d.date_acquisition,
        d.acquis_le_utc,
        year(d.date_acquisition) as annee,
        d.latitude,
        d.longitude,
        d.maille_id,
        d.code_departement,
        d.code_region,
        d.instrument,
        d.plateforme,
        d.produit_firms,
        d.classe_confiance,
        d.frp_mw,
        d.temperature_brillance_k,
        d.taille_pixel_scan_km,
        d.taille_pixel_trace_km,
        d.est_de_jour,
        d.classe_confiance = 'faible' as est_confiance_faible,
        coalesce(s.est_site_persistant, false) as est_site_persistant,
        coalesce(s.est_site_industriel, false) as est_site_industriel,
        case when s.est_site_industriel then s.site_industriel_proche end
            as site_industriel_proche,
        d.ingere_le
    from detections as d
    left join sites as s
        on s.maille_id = d.maille_id and s.annee = year(d.date_acquisition)

)

select
    *,
    not est_confiance_faible and not est_site_persistant as est_feu_probable,
    case
        when est_site_industriel then 'site industriel'
        when est_site_persistant then 'source de chaleur persistante'
        when est_confiance_faible then 'confiance faible'
    end as motif_exclusion
from qualifiees

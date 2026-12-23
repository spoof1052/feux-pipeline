-- Détections à rapprocher des feux déclarés (`fct_incendies_declares`), avec leur position en
-- Lambert-93 : projetée ici une fois par détection, et non une fois par couple comparé.
--
-- Les feux probables, plus les détections écartées des cartes comme « site industriel » ou
-- « source de chaleur persistante » (voir `fct_incendies_declares`).

{{ config(materialized='table') }}

select
    detection_id, date_acquisition, latitude, longitude, instrument, est_feu_probable,
    ST_Transform(
        ST_Point(longitude, latitude), 'EPSG:4326', 'EPSG:2154', always_xy := true
    ) as geometrie_l93
from {{ ref('fct_detections') }}
where est_feu_probable
    or motif_exclusion in ('site industriel', 'source de chaleur persistante')

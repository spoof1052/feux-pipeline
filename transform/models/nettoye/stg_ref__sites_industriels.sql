-- Couche nettoyée : établissements industriels du registre IREP (déjà en WGS 84).
-- Une vue suffit : la table est petite et ne sert qu'au repérage des sites persistants.

select
    identifiant as site_id,
    nom,
    activite,
    latitude,
    longitude
from {{ source('referentiel', 'ref_sites_industriels') }}
where latitude is not null and longitude is not null

-- Alerte (non bloquante) si le registre des sites industriels est vide : seule la règle
-- statistique des sites persistants écarte alors les sources de chaleur industrielles.
{{ config(severity='warn') }}

select count(*) as nb_sites
from {{ source('referentiel', 'ref_sites_industriels') }}
having count(*) = 0

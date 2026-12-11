-- Alerte (non bloquante) : aucune publication réussie depuis plus de 48 heures.
-- La fraîcheur dbt surveille l'ingestion ; ce contrôle surveille ce que voit le public.
-- Sans historique (premier lancement), il ne renvoie rien.
{{ config(severity='warn') }}

select max(fin) as derniere_publication
from {{ ref('obs_executions') }}
where statut = 'publiee'
having max(fin) < cast(now() as timestamp) - interval 48 hour

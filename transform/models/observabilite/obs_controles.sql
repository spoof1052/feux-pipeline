-- Observabilité : historique de chaque contrôle dbt (tests de données et tests unitaires).
-- Les résultats de l'exécution en cours n'y sont pas encore : ils sont enregistrés juste
-- après le `dbt build` qui construit cette table. Ils figurent dans le manifeste publié.

with resultats as (

    select * from {{ source('meta', 'resultats_dbt') }}
    where type_noeud in ('test', 'unit_test')

)

select
    unique_id,
    any_value(nom) as nom,
    any_value(type_noeud) as type_noeud,
    count(*) as nb_executions,
    count(*) filter (where statut = 'pass') as nb_reussites,
    count(*) filter (where statut = 'warn') as nb_alertes,
    count(*) filter (where statut in ('fail', 'error')) as nb_echecs,
    arg_max(statut, execute_le) as dernier_statut,
    max(execute_le) as derniere_execution,
    max(execute_le) filter (where statut in ('warn', 'fail', 'error')) as dernier_probleme_le,
    round(avg(duree_s), 3) as duree_moyenne_s
from resultats
group by unique_id

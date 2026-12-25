-- Couples de blocs voisins dans l'espace et dans le temps (chaque couple dans les deux sens) :
-- deux blocs sont voisins si une maille-jour de l'un est voisine d'une maille-jour de l'autre.
-- Ce sont les liens qui forment les épisodes de feu dans `fct_mailles_jours`.
--
-- On cherche chaque case voisine par égalité (jour, ligne, colonne), et non par des écarts :
-- sur un an d'Australie, 10 s au lieu de 158 s.

{{ config(materialized='table') }}

{%- set v = var('episode_voisinage_mailles') %}
{%- set j = var('episode_ecart_jours') %}

with jours as (

    -- Rang du jour, sans compter ceux où le satellite n'a rien envoyé (Australie) : un feu vu
    -- juste avant et juste après une panne reste un seul feu.
    select
        date_acquisition,
        date_acquisition - cast((
            select count(*) from {{ ref('int_jours_sans_satellite') }} as s
            where s.jour < d.date_acquisition
        ) as integer) as jour_vu
    from (select distinct date_acquisition from {{ ref('int_mailles_jours') }}) as d

),

cases_voisines as (

    select
        n.bloc_id,
        jours.jour_vu + cast(dj.v as integer) as jour_vu,
        n.ligne + dl.v as ligne,
        n.colonne + dc.v as colonne
    from {{ ref('int_mailles_jours') }} as n
    inner join jours using (date_acquisition)
    cross join range(-{{ j }}, {{ j }} + 1) as dj(v)
    cross join range(-{{ v }}, {{ v }} + 1) as dl(v)
    cross join range(-{{ v }}, {{ v }} + 1) as dc(v)

)

select distinct a.bloc_id as depart, b.bloc_id as arrivee
from cases_voisines as a
inner join jours using (jour_vu)
inner join {{ ref('int_mailles_jours') }} as b using (date_acquisition, ligne, colonne)
where a.bloc_id <> b.bloc_id

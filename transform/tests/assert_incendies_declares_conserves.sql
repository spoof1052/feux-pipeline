-- Cohérence : l'appariement ne perd ni ne duplique aucun feu déclaré.

select
    (select count(*) from {{ ref('stg_bdiff__incendies') }}) as declares,
    (select count(*) from {{ ref('fct_incendies_declares') }}) as faits
where declares <> faits

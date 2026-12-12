-- Couche nettoyée : occupation du sol de chaque maille (Corine Land Cover 2018), avec son
-- milieu dominant. La végétation naturelle regroupe forêt et lande, que la BDIFF recense.

select
    maille_id,
    part_foret,
    part_lande,
    part_agricole,
    part_artificiel,
    part_autre,
    part_foret + part_lande as part_vegetation_naturelle,
    case greatest(part_foret, part_lande, part_agricole, part_artificiel, part_autre)
        when part_foret then 'forêt'
        when part_lande then 'lande'
        when part_agricole then 'agricole'
        when part_artificiel then 'artificiel'
        else 'autre'
    end as milieu_dominant
from {{ source('clc', 'clc_mailles') }}

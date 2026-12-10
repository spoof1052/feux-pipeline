{#
  Par défaut, dbt préfixe le schéma personnalisé par celui de la cible (« main_metier »).
  On veut des noms lisibles : nettoye, metier, referentiel.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}

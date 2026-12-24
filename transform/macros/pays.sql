-- Pays de la base : « france » (par défaut) ou « australie », d'après FEUX_PAYS.
{% macro pays() %}
    {{- return((env_var('FEUX_PAYS', '') | trim | lower) or 'france') -}}
{% endmacro %}

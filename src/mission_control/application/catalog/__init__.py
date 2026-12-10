"""Catalog operation specs, handlers, error mapping and services.

Services raise ItemRefused when an item is invalid or CatalogRefused when the catalog refuses
a call. The catalog domain uses catalog_refusal to convert either error once.
"""

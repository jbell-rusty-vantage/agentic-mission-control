"""Validate and compose workflow manifests against the visible catalog.

The operation specs and handlers bind the composer, draft checker and stage fit
to the API. The world reader brings catalog rows, provider data and registered
lookups to the compiler. Missing world data becomes a workflow refusal through
the domain error mapper. Manifest findings stay in the successful reply.
"""

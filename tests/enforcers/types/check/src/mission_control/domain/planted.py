"""A planted violation of types.check: a function with no annotations, which only strict mode refuses."""


def count_units(units):
    return len(units)

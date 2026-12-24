"""Check the public API boundary used by the release comparison."""

import griffe

from docs.check_api_breakage import public_api


def _api(
    exports: str = '["Parser"]', parameters: str = "text", extra: str = ""
) -> griffe.Module:
    modules = {
        "__init__.py": f"from .impl import Parser\n__all__ = {exports}",
        "impl.py": f"class Parser:\n    def parse(self, {parameters}): ...\n{extra}",
    }
    with griffe.temporary_visited_package("example", modules) as package:
        return public_api(package)


def test_internal_constant_removal_is_compatible():
    old = _api(extra="PATTERN = 'old'")
    assert not list(griffe.find_breaking_changes(old, _api()))


def test_removing_name_from_all_breaks_api_even_if_still_imported():
    (change,) = griffe.find_breaking_changes(_api(), _api(exports="[]"))
    assert isinstance(change, griffe.ObjectRemovedBreakage)
    assert change.obj.name == "Parser"


def test_required_parameter_on_reexported_class_breaks_api():
    new = _api(parameters="text, options")
    (change,) = griffe.find_breaking_changes(_api(), new)
    assert isinstance(change, griffe.ParameterAddedRequiredBreakage)
    assert change.obj.name == "parse"

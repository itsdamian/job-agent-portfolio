"""import-linter contract type: a package may import only what is explicitly allowed.

The built-in ``forbidden`` contract is a denylist, so a newly added package or third-party
library would slip through unnoticed. This contract is an allowlist over *direct* imports:

- ``source_modules``: packages under check (their descendants included).
- ``allowed_modules``: internal modules (and their descendants) the sources may import.
  A source may always import its own descendants.
- ``as_packages``: optional, default true. When false, only the source module itself is
  checked and it gets no implicit permission to import its descendants (used for the
  root ``jobagent/__init__.py``, which would otherwise contain every package).
- ``allowed_external``: optional. When given, third-party imports are restricted to these
  top-level packages plus the standard library. When omitted, third-party imports are not
  checked by this contract.

Import-linter puts the working directory on sys.path, so this module is registered in
pyproject.toml as ``tests.architecture.allowlist_contract.AllowlistContract``.
"""

import sys

import grimp
from importlinter import Contract, ContractCheck, fields, output

STDLIB = frozenset(sys.stdlib_module_names)


def _within(module: str, package: str) -> bool:
    return module == package or module.startswith(package + ".")


class AllowlistContract(Contract):
    type_name = "allowlist"

    source_modules = fields.ListField(subfield=fields.StringField())
    allowed_modules = fields.ListField(subfield=fields.StringField(), required=False, default=[])
    allowed_external = fields.ListField(subfield=fields.StringField(), required=False)
    as_packages = fields.BooleanField(required=False, default=True)

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        root_packages = self.session_options["root_packages"]
        restrict_external = self.allowed_external is not None
        allowed_external = set(self.allowed_external or [])
        violations = []

        for source in self.source_modules:
            if source not in graph.modules:
                raise ValueError(f"Module '{source}' does not exist.")
            if self.as_packages:
                importers = {source} | graph.find_descendants(source)
                allowed = [source, *self.allowed_modules]
            else:
                importers = {source}
                allowed = list(self.allowed_modules)
            for importer in sorted(importers):
                for imported in sorted(graph.find_modules_directly_imported_by(importer)):
                    if any(_within(imported, root) for root in root_packages):
                        ok = any(_within(imported, a) for a in allowed)
                    elif restrict_external:
                        top = imported.split(".")[0]
                        ok = top in STDLIB or top in allowed_external
                    else:
                        ok = True
                    if not ok:
                        lines = sorted(
                            d["line_number"]
                            for d in graph.get_import_details(importer=importer, imported=imported)
                        )
                        violations.append((importer, imported, lines))

        return ContractCheck(kept=not violations, metadata={"violations": violations})

    def render_broken_contract(self, check: ContractCheck) -> None:
        for importer, imported, lines in check.metadata["violations"]:
            where = ", ".join(f"l.{n}" for n in lines)
            output.print_error(f"{importer} -> {imported} ({where}) is not allowed", bold=False)
            output.new_line()


class RestrictedExternalContract(Contract):
    """Third-party packages that only the given internal packages may import directly.

    Unlike the built-in ``protected`` contract, a package that nobody imports yet (or that
    is not installed) is fine: the graph is built statically, so any future import of it
    still appears as a node and is checked.
    """

    type_name = "restricted_external"

    external_packages = fields.ListField(subfield=fields.StringField())
    allowed_importers = fields.ListField(subfield=fields.StringField())

    def check(self, graph: grimp.ImportGraph, verbose: bool) -> ContractCheck:
        violations = []
        for package in self.external_packages:
            if package not in graph.modules:
                continue
            for importer in sorted(graph.find_modules_that_directly_import(package)):
                if any(_within(importer, a) for a in self.allowed_importers):
                    continue
                lines = sorted(
                    d["line_number"]
                    for d in graph.get_import_details(importer=importer, imported=package)
                )
                violations.append((importer, package, lines))
        return ContractCheck(kept=not violations, metadata={"violations": violations})

    render_broken_contract = AllowlistContract.render_broken_contract

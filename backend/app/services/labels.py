"""Display names shared by the API, the audit log, reports and emails."""


def antibody_label(ab) -> str | None:
    """An antibody's display name: an IVD kit's product name, else "CD3-PE".

    IVD kits have a product name and no target or fluorochrome, so
    formatting the target and fluorochrome alone shows "None None".
    Takes an ``Antibody`` or any row with ``name``, ``target`` and
    ``fluorochrome``.
    """
    if not ab:
        return None
    return ab.name or "-".join(filter(None, [ab.target, ab.fluorochrome])) or "Unnamed"

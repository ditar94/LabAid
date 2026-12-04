"""The bundled Sysmex catalog holds product names exactly as Sysmex prints them.

The catalog is scraped from Sysmex's site, whose product data escapes "/" as
"\\/". Copying that escape into the generated module showed labs names such as
"TCR gamma\\/delta" when a scan pre-filled a new reagent, and an unknown "\\/"
escape is slated to become a SyntaxError in a future Python, which would stop
the whole catalog (and Sysmex scan lookups) from importing.
"""

from app.services.sysmex_catalog import SYSMEX_CATALOG, lookup_sysmex_catalog


def test_no_catalog_text_keeps_a_json_escape():
    """No name, target, fluorochrome or clone contains a backslash."""
    offenders = [
        product.catalog_number
        for product in SYSMEX_CATALOG.values()
        for text in (product.name, product.target, product.fluorochrome, product.clone)
        if text and "\\" in text
    ]
    assert offenders == []


def test_slashed_product_names_read_as_printed():
    """A product with a slash in its name pre-fills the plain slash."""
    product = lookup_sysmex_catalog("AC827019")
    assert product.name == "CyFlow TCR gamma/delta PE"
    assert product.target == "TCR gamma/delta"
    assert product.fluorochrome == "PE"

"""Regression tests for the one guarded reader of untrusted XML the skills share."""

from __future__ import annotations

import sys
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import nesting_depth
import xml_reader
from xml_reader import CONTENT_ERRORS, XmlRefused, declares_long_namespace, read_xml

DOCTYPE_REFUSED = "the document declares a DOCTYPE, which could expand entities without bound"
ENTITY_REFUSED = "the document declares an ENTITY, which could expand without bound"
NOT_WELL_FORMED = "the document is not well-formed XML: "
LONG_NAMESPACE = "the document declares an XML namespace longer than 200 characters, which this reader refuses"


class ReaderTestCase(unittest.TestCase):
    def refusal(self, text: str) -> str:
        with self.assertRaises(XmlRefused) as raised:
            read_xml(text)
        return str(raised.exception)

    def assert_refused(self, text: str, reason: str) -> None:
        self.assertEqual(reason, self.refusal(text))


class RefusalTests(ReaderTestCase):
    def test_a_doctype_is_refused(self) -> None:
        self.assert_refused('<?xml version="1.0"?>\n<!DOCTYPE Project>\n<Project />', DOCTYPE_REFUSED)

    def test_an_internal_entity_is_refused_before_it_expands(self) -> None:
        laughs = (
            '<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
            "<lolz>&lol2;</lolz>"
        )
        self.assert_refused(laughs, DOCTYPE_REFUSED)

    def test_an_external_entity_is_refused_before_anything_is_fetched(self) -> None:
        self.assert_refused(
            '<!DOCTYPE Solution [<!ENTITY ext SYSTEM "file:///C:/Windows/win.ini">]><Solution>&ext;</Solution>',
            DOCTYPE_REFUSED,
        )
        self.assert_refused(
            '<!DOCTYPE Solution SYSTEM "https://example.invalid/solution.dtd"><Solution />', DOCTYPE_REFUSED
        )

    def test_an_entity_declaration_without_a_doctype_is_refused(self) -> None:
        self.assert_refused('<Project><!ENTITY % p SYSTEM "p.dtd"></Project>', ENTITY_REFUSED)

    def test_refusal_comes_before_the_parse(self) -> None:
        # Neither document is well-formed, so only a refusal made before parsing names the declaration.
        self.assert_refused("<!DOCTYPE", DOCTYPE_REFUSED)
        self.assert_refused("<!ENTITY", ENTITY_REFUSED)

    def test_declaration_text_in_a_comment_or_cdata_still_refuses(self) -> None:
        # The reader never tokenizes the document to decide what a declaration is: any declaration text refuses it,
        # so no comment or CDATA section can carry one past the guard.
        self.assert_refused("<Project><!-- see <!DOCTYPE in the docs --></Project>", DOCTYPE_REFUSED)
        self.assert_refused("<Project><![CDATA[<!ENTITY x 'y'>]]></Project>", ENTITY_REFUSED)

    def test_a_lowercase_doctype_is_not_xml_and_is_refused_by_the_parser(self) -> None:
        # XML names are case-sensitive, so the refusal matches the declaration as XML spells it; the parser refuses
        # any other spelling before it could declare anything.
        self.assertTrue(self.refusal("<!doctype Project><Project />").startswith(NOT_WELL_FORMED))

    def test_an_undeclared_entity_reference_never_resolves(self) -> None:
        # Expat's wording of this reason differs between versions, so only its start is pinned.
        self.assertTrue(self.refusal("<Solution>&ext;</Solution>").startswith(NOT_WELL_FORMED + "undefined entity"))

    def test_a_document_that_is_not_well_formed_is_refused_with_the_parsers_reason(self) -> None:
        self.assert_refused("", "the document is not well-formed XML: no element found: line 1, column 0")
        self.assert_refused(
            '<Solution><Project Path="Lib/Lib.csproj">\n',
            "the document is not well-formed XML: no element found: line 2, column 0",
        )

    def test_the_error_is_a_value_error(self) -> None:
        self.assertTrue(issubclass(XmlRefused, ValueError))


class DepthTests(ReaderTestCase):
    def test_elements_nested_one_level_past_the_shared_limit_are_refused(self) -> None:
        past = nesting_depth.DEPTH_LIMIT + 1
        for levels in (past, 100_000):
            with self.subTest(levels=levels):
                self.assert_refused(
                    "<a>" * levels + "</a>" * levels, "the document nests elements deeper than 100 levels"
                )

    def test_elements_nested_to_the_shared_limit_parse(self) -> None:
        limit = nesting_depth.DEPTH_LIMIT
        element = read_xml("<a>" * (limit - 1) + "<b/>" + "</a>" * (limit - 1))
        for _ in range(limit - 1):
            element = element[0]
        self.assertEqual("b", element.tag)


class NamespaceTests(ReaderTestCase):
    def test_a_namespace_past_the_limit_is_refused_wherever_and_however_it_is_declared(self) -> None:
        long = "u" * 201
        for text in (
            f'<Project xmlns="{long}"/>',
            f'<Project xmlns:x="{long}"/>',
            f'<Project xmlns="short" xmlns:x="{long}"/>',
            f'<Project><Item><Inner xmlns="{long}"/></Item></Project>',
            f'<Project xmlns="{"&amp;" * 201}"/>',
            # The refusal is given for what the parser reached first, so a fault after it is not the reason.
            f'<Project xmlns="{long}"><unclosed></Project>',
        ):
            with self.subTest(text[:40]):
                self.assert_refused(text, LONG_NAMESPACE)

    def test_a_namespace_at_the_limit_is_read_as_the_parser_reads_it(self) -> None:
        name = "u" * 200
        root = read_xml(f'<P xmlns="{name}" xmlns:x="{name}">a<!-- b -->c<x:Q x:r="1"/>d<R xmlns=""/><?s t?>e</P>')
        self.assertEqual([f"{{{name}}}P", f"{{{name}}}Q", "R"], [element.tag for element in root.iter()])
        self.assertEqual({f"{{{name}}}r": "1"}, root[0].attrib)
        self.assertEqual(["ac", "d", "e"], [root.text, root[0].tail, root[1].tail])

    def test_a_long_namespace_that_no_element_declares_is_text(self) -> None:
        written = f'xmlns="{"u" * 201}"'
        for text in (
            f"<P>{written}</P>",
            f"<P><!-- <a {written}/> --></P>",
            f"<P><![CDATA[<a {written}/>]]></P>",
            f"<P a='{written}'/>",
            f"<P xmlnsa='{written}'/>",
        ):
            with self.subTest(text[:20]):
                self.assertEqual("P", read_xml(text).tag)

    def test_a_refused_namespace_is_never_copied_into_the_names_that_use_it(self) -> None:
        namespace = "u" * 100_000
        elements = "".join(f"<a{index}/>" for index in range(1_000))
        attributes = " ".join(f'x:a{index}="1"' for index in range(1_000))
        for text in (
            f'<Project xmlns="{namespace}">{elements}</Project>',
            f'<Project xmlns:x="{namespace}" {attributes}/>',
        ):
            with self.subTest(text[:12]):
                tracemalloc.start()
                try:
                    self.assert_refused(text, LONG_NAMESPACE)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertLess(peak, 20 * len(text), "these names hold the namespace a thousand times")

    def test_the_parse_that_reads_declarations_refuses_a_document_type_and_an_entity_itself(self) -> None:
        # Each caller refuses these in the text first, so only a direct call shows this parser's own refusal.
        for declared in (
            "<!DOCTYPE P>",
            '<!DOCTYPE P [<!ENTITY a "aaaa">]>',
            '<!DOCTYPE P [<!ENTITY a SYSTEM "file:///a">]>',
            '<!DOCTYPE P SYSTEM "https://example.invalid/p.dtd">',
        ):
            for document in (f"{declared}<P/>", f"{declared}<P/>".encode()):
                with self.subTest(declared, kind=type(document).__name__):
                    with self.assertRaises(XmlRefused) as raised:
                        declares_long_namespace(document)
                    self.assertEqual("the document declares a document type or an entity", str(raised.exception))

    def test_a_refused_namespace_never_reaches_the_parser_that_expands_names(self) -> None:
        # That parser reads on past a refusal its target raises, and expands each later element's attributes too.
        text = f'<Project xmlns:x="{"u" * 201}"><a x:b="1"/></Project>'
        with mock.patch("xml.etree.ElementTree.fromstring") as parsed:
            self.assert_refused(text, LONG_NAMESPACE)
        parsed.assert_not_called()


class ParseTests(ReaderTestCase):
    def test_a_clean_document_parses(self) -> None:
        root = read_xml(
            '<Solution>\n  <Project Path="Lib/Lib.csproj" />\n  <Project Path="App/App.csproj" />\n</Solution>'
        )
        self.assertEqual("Solution", root.tag)
        self.assertEqual(
            ["Lib/Lib.csproj", "App/App.csproj"], [project.get("Path") for project in root.iter("Project")]
        )

    def test_a_byte_order_mark_is_dropped_before_the_declaration(self) -> None:
        root = read_xml('\ufeff<?xml version="1.0" encoding="windows-1252"?><NoWarn>\u00e9</NoWarn>')
        self.assertEqual("\u00e9", root.text)
        self.assertEqual("Project", read_xml("\ufeff<Project />").tag)

    def test_only_the_leading_declaration_is_stripped(self) -> None:
        self.assertTrue(self.refusal('<a/><?xml version="1.0"?>').startswith(NOT_WELL_FORMED))


@pytest.mark.parametrize("encoding", ["windows-1252", "utf-16", "iso-8859-1"])
def test_a_declaration_naming_another_encoding_never_overrides_the_decoded_text(encoding: str) -> None:
    root = read_xml(f'  <?xml version="1.0" encoding="{encoding}"?>\n<NoWarn>CS1591;\u00e9</NoWarn>')
    assert root.text == "CS1591;\u00e9"


def test_the_family_is_the_refusal_and_it_covers_a_declaration_and_a_malformed_document() -> None:
    assert (XmlRefused,) == CONTENT_ERRORS
    for text in ("<!DOCTYPE a><a/>", "<a>"):
        with pytest.raises(CONTENT_ERRORS):
            read_xml(text)


def test_the_readers_that_raise_the_family_are_named() -> None:
    assert xml_reader.CONTENT_READERS == ("read_xml",)

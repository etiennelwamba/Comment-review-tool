"""Read Office comments and write the downloadable Word report."""

from collections import Counter, defaultdict
from io import BytesIO
import posixpath
import re
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile


COMMENT_HEADERS = {
    "comment", "comments", "feedback", "review comment", "review comments",
    "reviewer comment", "reviewer comments", "remark", "remarks", "observation",
    "observations", "note", "notes", "issue", "issues", "suggestion", "suggestions",
    "review feedback", "reviewer feedback", "reviewer notes", "review notes", "proposed change", "proposed changes",
}
AUTHOR_HEADERS = {"author", "reviewer", "commenter", "submitted by", "from"}
TOPIC_HEADERS = {"section", "unit", "topic", "chapter", "category", "heading"}
MAX_EXPANDED_BYTES = 100 * 1024 * 1024
MAX_ENTRIES = 5000


def office_xml(archive, name):
    try:
        data = archive.read(name)
    except KeyError:
        return None
    parser = ET.XMLParser()
    root = ET.fromstring(data, parser=parser)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
        node.attrib = {key.rsplit("}", 1)[-1]: value for key, value in node.attrib.items()}
    return root


def relationships(archive, part):
    directory, filename = posixpath.split(part)
    root = office_xml(archive, posixpath.join(directory, "_rels", filename + ".rels"))
    if root is None:
        return {}
    return {
        item.get("Id"): (
            item.get("Type", "").rsplit("/", 1)[-1],
            posixpath.normpath(posixpath.join(directory, item.get("Target", ""))).lstrip("/"),
        )
        for item in root
        if item.get("TargetMode") != "External" and item.get("Target")
    }


def text_runs(node, *, word=False):
    if node is None:
        return ""
    chunks = []
    for item in node.iter():
        if item.tag == "t":
            chunks.append(item.text or "")
        elif word and item.tag in {"br", "cr", "tab"}:
            chunks.append("\t" if item.tag == "tab" else "\n")
    return "".join(chunks)


def word_text(node):
    return "\n".join(text_runs(p, word=True) for p in node.iter("p")).strip()


class Entries:
    def __init__(self, filename):
        self.filename = filename
        self.items = []

    def add(self, text, location, kind, *, author="", topic="", context=""):
        if not text.strip():
            return
        if len(self.items) >= MAX_ENTRIES:
            raise ValueError(f"The file contains more than {MAX_ENTRIES:,} text entries. Split it into smaller files.")
        self.items.append({
            "text": text.strip(), "file": self.filename, "location": location,
            "kind": kind, "author": author.strip(), "topic_hint": topic.strip(),
            "context": context.strip(),
        })


def header_roles(values):
    labels = {key: " ".join(value.strip().lower().rstrip(":").split()) for key, value in values.items()}
    return (
        [key for key, label in labels.items() if label in COMMENT_HEADERS],
        next((key for key, label in labels.items() if label in AUTHOR_HEADERS), None),
        next((key for key, label in labels.items() if label in TOPIC_HEADERS), None),
    )


def word_anchors(parts):
    locations = {}
    ranges = defaultdict(list)
    for label, part in parts:
        active = set()
        for index, paragraph in enumerate(part.iter("p"), 1):
            location = f"{label} {index}"
            for item in paragraph.iter():
                comment_id = item.get("id")
                if item.tag == "commentRangeStart":
                    active.add(comment_id)
                    locations.setdefault(comment_id, location)
                elif item.tag == "commentRangeEnd":
                    active.discard(comment_id)
                elif item.tag == "commentReference":
                    locations.setdefault(comment_id, location)
                elif item.tag == "t" and item.text:
                    for key in active:
                        if len(ranges[key]) < 200:
                            ranges[key].append(item.text)
            for key in active:
                if len(ranges[key]) < 200:
                    ranges[key].append("\n")
    return locations, ranges


def extract_word(archive, entries):
    document = office_xml(archive, "word/document.xml")
    if document is None or document.find("body") is None:
        raise ValueError("The Word document body could not be opened.")
    parts = [("Paragraph", document.find("body"))]
    links = relationships(archive, "word/document.xml")
    comments_part = "word/comments.xml"
    for kind, target in links.values():
        if kind == "comments":
            comments_part = target
        if kind in {"header", "footer", "footnotes", "endnotes"}:
            part = office_xml(archive, target)
            if part is not None:
                parts.append((f"{posixpath.splitext(posixpath.basename(target))[0].capitalize()} paragraph", part))

    locations, ranges = word_anchors(parts)
    comments = office_xml(archive, comments_part)
    if comments is not None:
        for index, comment in enumerate(comments.iter("comment"), 1):
            comment_id = comment.get("id")
            entries.add(word_text(comment), locations.get(comment_id, f"Word comment {index}"),
                        "Word comment", author=comment.get("author", ""),
                        context="".join(ranges[comment_id])[:2000])

    for label, part in parts:
        paragraphs = {p: number for number, p in enumerate(part.iter("p"), 1)}
        consumed = set()
        for table_index, table in enumerate(part.iter("tbl"), 1):
            roles = ([], None, None)
            for row_index, row in enumerate(table.findall("tr"), 1):
                cells = row.findall("tc")
                values = {index: word_text(cell) for index, cell in enumerate(cells)}
                detected = header_roles(values)
                if detected[0] and (len(cells) > 1 or row_index == 1 or not roles[0]):
                    roles = detected
                    for cell in cells:
                        consumed.update(cell.iter("p"))
                elif roles[0]:
                    for index, cell in enumerate(cells):
                        if index not in roles[1:]:
                            kind = "Comment column" if index in roles[0] else "Document text"
                            location = f"{label} table {table_index}, row {row_index}, column {index + 1}"
                            entries.add(values[index], location, kind, author=values.get(roles[1], ""),
                                        topic=values.get(roles[2], ""))
                        consumed.update(cell.iter("p"))
        heading = ""
        for paragraph, number in paragraphs.items():
            if paragraph in consumed:
                continue
            content = text_runs(paragraph, word=True)
            style = paragraph.find("./pPr/pStyle")
            if style is not None and style.get("val", "").lower().startswith(("heading", "title")):
                heading = content.strip()
            entries.add(content, f"{label} {number}", "Document text", topic=heading)


def cell_value(cell, shared_strings):
    kind = cell.get("t", "n")
    value = cell.findtext("v", "")
    if kind == "s":
        try:
            return shared_strings[int(value)] if int(value) >= 0 else ""
        except (IndexError, ValueError):
            return ""
    if kind == "inlineStr":
        return text_runs(cell.find("is"))
    return value if kind not in {"b", "e"} else ""


def extract_sheet_comments(archive, links, entries, sheet_name, cell_values, people):
    threaded_cells = set()
    for kind, part in links.values():
        if kind.lower() not in {"threadedcomment", "threadedcomments"}:
            continue
        root = office_xml(archive, part)
        if root is None:
            continue
        for comment in root:
            if comment.tag.lower() != "threadedcomment":
                continue
            cell = comment.get("ref", "")
            contents = comment.findtext("text", comment.findtext("Text", ""))
            if contents.strip():
                threaded_cells.add(cell)
            entries.add(contents, f"{sheet_name}!{cell}", "Excel threaded comment",
                        author=people.get(comment.get("personId", ""), ""), context=cell_values.get(cell, ""))

    for kind, part in links.values():
        if kind != "comments":
            continue
        root = office_xml(archive, part)
        if root is None:
            continue
        authors = {str(index): (item.text or "") for index, item in enumerate(root.findall("./authors/author"))}
        for note in root.findall("./commentList/comment"):
            cell = note.get("ref", "")
            content = text_runs(note.find("text"))
            if cell in threaded_cells and content.lstrip().lower().startswith("[threaded comment]"):
                continue
            entries.add(content, f"{sheet_name}!{cell}", "Excel note",
                        author=authors.get(note.get("authorId"), ""), context=cell_values.get(cell, ""))


def extract_excel(archive, entries):
    part = "xl/workbook.xml"
    workbook = office_xml(archive, part)
    if workbook is None:
        raise ValueError("The Excel workbook could not be opened.")
    links = relationships(archive, part)
    shared_strings = []
    people = {}
    for kind, target in links.values():
        if kind == "sharedStrings":
            root = office_xml(archive, target)
            if root is not None:
                shared_strings = [text_runs(item) for item in root.iter("si")]
        elif kind in {"person", "persons"}:
            root = office_xml(archive, target)
            if root is not None:
                people.update({item.get("id"): item.get("displayName", "") for item in root.iter("person")})

    for sheet in workbook.findall("./sheets/sheet"):
        kind, target = links.get(sheet.get("id"), ("", ""))
        if kind != "worksheet":
            continue
        root = office_xml(archive, target)
        if root is None:
            raise ValueError(f"A worksheet could not be opened in {entries.filename}.")
        name = sheet.get("name", "Sheet")
        cell_values = {cell.get("r"): cell_value(cell, shared_strings) for cell in root.iter("c")}
        extract_sheet_comments(archive, relationships(archive, target), entries, name, cell_values, people)

        roles = ([], None, None)
        for row in root.findall("./sheetData/row"):
            cells = {re.sub(r"\d+$", "", cell.get("r", "")): cell for cell in row.findall("c")}
            values = {column: cell_values[cell.get("r")] for column, cell in cells.items()}
            detected = header_roles(values)
            if detected[0] and (not roles[0] or detected[1] or detected[2] or len(detected[0]) > 1):
                roles = detected
                continue
            for column, cell in cells.items():
                if column in roles[1:]:
                    continue
                if column in roles[0]:
                    entry_kind = "Comment column"
                elif cell.get("t") in {"s", "inlineStr", "str"}:
                    entry_kind = "Worksheet text"
                else:
                    continue
                entries.add(values[column], f"{name}!{cell.get('r')}", entry_kind,
                            author=values.get(roles[1], ""), topic=values.get(roles[2], name))


def extract(filename, contents):
    extension = posixpath.splitext(filename.lower())[1]
    if extension not in {".docx", ".xlsx"}:
        raise ValueError("Choose a .docx or .xlsx file.")
    entries = Entries(filename)
    try:
        with ZipFile(BytesIO(contents)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_EXPANDED_BYTES:
                raise ValueError("The expanded Office file is larger than 100 MB. Split it into smaller files.")
            (extract_word if extension == ".docx" else extract_excel)(archive, entries)
    except (BadZipFile, ET.ParseError, RuntimeError, NotImplementedError) as error:
        raise ValueError("The Office file is damaged, encrypted, or in an unsupported format.") from error
    return entries.items


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
ET.register_namespace("w", W)
CONTENT_TYPES = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""
RELATIONSHIPS = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}" Target="{target}"/>
</Relationships>"""
DECISION_LABELS = {"respond": "Response", "skip": "Skipped", "insert": "Proposed edit"}


def word_element(parent, tag, **attrs):
    return ET.SubElement(parent, f"{{{W}}}{tag}", {f"{{{W}}}{key}": str(val) for key, val in attrs.items()})


def report_paragraph(body, content, style="Normal"):
    p = word_element(body, "p")
    word_element(word_element(p, "pPr"), "pStyle", val=style)
    run = word_element(p, "r")
    # The XML format disallows these controls, which spreadsheet cells may contain.
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", content)
    for index, line in enumerate(cleaned.split("\n")):
        if index:
            word_element(run, "br")
        node = word_element(run, "t")
        node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        node.text = line


def report_styles():
    styles = ET.Element(f"{{{W}}}styles")
    definitions = (
        ("Normal", "Normal", 22, "243446", 130, None),
        ("Title", "Title", 54, "172B40", 220, None),
        ("Heading1", "heading 1", 34, "075E54", 170, 0),
        ("Heading2", "heading 2", 26, "172B40", 120, 1),
        ("Source", "Source", 19, "475569", 100, None),
    )
    for identifier, name, size, color, after, level in definitions:
        style = word_element(styles, "style", type="paragraph", styleId=identifier)
        word_element(style, "name", val=name)
        if identifier != "Normal":
            word_element(style, "basedOn", val="Normal")
        pp = word_element(style, "pPr")
        if level is not None:
            word_element(pp, "keepNext")
        word_element(pp, "spacing", before=160 if level is not None else 0, after=after)
        if level is not None:
            word_element(pp, "outlineLvl", val=level)
        rp = word_element(style, "rPr")
        word_element(rp, "rFonts", ascii="Calibri", hAnsi="Calibri")
        if identifier in {"Title", "Heading1", "Heading2"}:
            word_element(rp, "b")
        word_element(rp, "color", val=color)
        word_element(rp, "sz", val=size)
    return styles


def build_report(groups, summaries):
    doc = ET.Element(f"{{{W}}}document")
    body = word_element(doc, "body")
    items = [entry for entries in groups.values() for entry in entries]
    totals = Counter(entry["decision"] for entry in items)
    source_names = list(dict.fromkeys(entry["file"] for entry in items))
    report_paragraph(body, "Comment review report", "Title")
    report_paragraph(body, f"{len(items)} reviewed  |  {totals['respond']} responses  |  "
                     f"{totals['skip']} skipped  |  {totals['insert']} proposed edits")
    report_paragraph(body, "Source files · " + ", ".join(source_names), "Source")
    report_paragraph(body, "Summary by topic", "Heading1")
    for topic, entries in groups.items():
        report_paragraph(body, topic, "Heading2")
        counts = Counter(entry["decision"] for entry in entries)
        report_paragraph(body, f"{len(entries)} comments  |  {counts['respond']} responses  |  "
                         f"{counts['skip']} skipped  |  {counts['insert']} proposed edits", "Source")
        report_paragraph(body, summaries[topic])
    report_paragraph(body, "Decision log", "Heading1")
    for topic, entries in groups.items():
        report_paragraph(body, topic, "Heading2")
        for entry in entries:
            source = " · ".join(filter(None, (entry["id"], entry["file"], entry["location"], entry["author"])))
            report_paragraph(body, source, "Source")
            report_paragraph(body, entry["text"])
            decision = DECISION_LABELS[entry["decision"]]
            details = entry["response"]
            report_paragraph(body, f"{decision} — {details}" if details else decision)
    section = word_element(body, "sectPr")
    word_element(section, "pgSz", w=11906, h=16838)
    word_element(section, "pgMar", top=1100, right=1250, bottom=1100, left=1250, header=500, footer=500, gutter=0)
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", RELATIONSHIPS.format(kind="officeDocument", target="word/document.xml"))
        archive.writestr("word/_rels/document.xml.rels", RELATIONSHIPS.format(kind="styles", target="styles.xml"))
        archive.writestr("word/document.xml", ET.tostring(doc, encoding="utf-8", xml_declaration=True))
        archive.writestr("word/styles.xml", ET.tostring(report_styles(), encoding="utf-8", xml_declaration=True))
    return output.getvalue()

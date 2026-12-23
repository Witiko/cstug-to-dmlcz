"""Extract the pages of an article from the PDF of an issue, keeping only the objects that the pages need.

Copying the pages of an article one by one into a new PDF also copies everything that the pages refer to. In a
tagged PDF, the structure destinations of links refer to the structure tree, which refers to all pages of the issue,
so that the PDF of every article would contain the whole issue. Instead, we clone the issue, replace the links to the
other articles with links to their URLs, remove the other pages, prune the structure tree and the other document-level
structures to the remaining pages, and drop the objects that are no longer used.

This is a port of BulletinPages.java from the CSTUG Bulletin, which does the same with Apache PDFBox.
"""

from enum import Enum
from typing import Callable, Dict, List, Optional, Set

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    IndirectObject,
    NameObject,
    NullObject,
    NumberObject,
    PdfObject,
    TextStringObject,
)


class Remains(Enum):
    """What remains of a structure element when only the content on the selected pages is kept."""
    CONTENT = 1
    NOTHING = 2
    NEVER_HAD_CONTENT = 3


def resolve(obj: Optional[PdfObject]) -> Optional[PdfObject]:
    return obj.get_object() if isinstance(obj, IndirectObject) else obj


def as_list(obj: Optional[PdfObject]) -> List[PdfObject]:
    """Return the entries of an array, a single object as a list of one entry, or no entries for nothing."""
    obj = resolve(obj)
    if obj is None or isinstance(obj, NullObject):
        return []
    if isinstance(obj, ArrayObject):
        return list(obj)
    return [obj]


def single_or_array(entries: List[PdfObject]) -> PdfObject:
    return entries[0] if len(entries) == 1 else ArrayObject(entries)


def is_struct_elem(obj: Optional[PdfObject]) -> bool:
    obj = resolve(obj)
    return isinstance(obj, DictionaryObject) and '/S' in obj and obj.get('/Type', '/StructElem') == '/StructElem'


def for_each_elem(k: Optional[PdfObject], function: Callable[[DictionaryObject], None], seen: Set[int]) -> None:
    """Visit all structure elements below a /K entry in document order."""
    for kid in as_list(k):
        kid = resolve(kid)
        if is_struct_elem(kid) and id(kid) not in seen:
            seen.add(id(kid))
            function(kid)
            for_each_elem(kid.raw_get('/K') if '/K' in kid else None, function, seen)


def read_tree(node: Optional[PdfObject], key: str) -> List[PdfObject]:
    """Return the keys and values of a name tree (key '/Names') or a number tree (key '/Nums') as a flat list."""
    node = resolve(node)
    if not isinstance(node, DictionaryObject):
        return []
    entries = as_list(node.raw_get(key)) if key in node else []
    for kid in as_list(node.raw_get('/Kids') if '/Kids' in node else None):
        entries.extend(read_tree(kid, key))
    return entries


def destination_page(destination: Optional[PdfObject]) -> Optional[DictionaryObject]:
    """Return the page of an explicit destination, possibly in a dictionary with the key /D."""
    destination = resolve(destination)
    if isinstance(destination, DictionaryObject):
        destination = resolve(destination.raw_get('/D')) if '/D' in destination else None
    if isinstance(destination, ArrayObject) and destination:
        page = resolve(destination[0])
        if isinstance(page, DictionaryObject):
            return page
    return None


def prune(element: DictionaryObject, inherited_page: Optional[int], pages: Set[int],
          annotations: Set[int], other_annotations: Set[int]) -> Remains:
    """Remove the content of a structure element that is not on the selected pages, together with the structure
    elements that had content only on the other pages."""
    page = id(element['/Pg']) if '/Pg' in element else inherited_page
    remaining: List[PdfObject] = []
    had_content, has_content = False, False
    for kid in as_list(element.raw_get('/K') if '/K' in element else None):
        kid_object = resolve(kid)
        if isinstance(kid_object, NumberObject):  # a marked-content identifier on the page of the structure element
            had_content = True
            keep = page in pages
            has_content |= keep
        elif is_struct_elem(kid_object):
            remains = prune(kid_object, page, pages, annotations, other_annotations)
            had_content |= remains != Remains.NEVER_HAD_CONTENT
            has_content |= remains == Remains.CONTENT
            keep = remains != Remains.NOTHING
        elif isinstance(kid_object, DictionaryObject):  # a marked-content reference or an object reference
            had_content = True
            reference_page = id(kid_object['/Pg']) if '/Pg' in kid_object else page
            if kid_object.get('/Type') == '/OBJR':
                obj = id(kid_object['/Obj']) if '/Obj' in kid_object else None
                keep = obj in annotations or obj not in other_annotations and reference_page in pages
            else:
                keep = reference_page in pages
            has_content |= keep
        else:
            keep = True
        if keep:
            remaining.append(kid)
    if '/Pg' in element and id(element['/Pg']) not in pages:
        del element[NameObject('/Pg')]
    if not had_content:
        return Remains.NEVER_HAD_CONTENT
    if not has_content:
        return Remains.NOTHING
    element[NameObject('/K')] = single_or_array(remaining)
    return Remains.CONTENT


def refers_to_target(item: DictionaryObject) -> bool:
    """Return whether an item of a table of contents or one of its children refers to its target."""
    if '/Ref' in item:
        return True
    return any(is_struct_elem(kid) and '/Ref' in resolve(kid) for kid in as_list(item.raw_get('/K') if '/K' in item else None))


def prune_struct_tree(writer: PdfWriter, root: DictionaryObject, pages: Set[int],
                      annotations: Set[int], other_annotations: Set[int]) -> Set[int]:
    """Reduce the structure tree to the selected pages; return the remaining structure elements."""
    root_kids = [
        kid for kid in as_list(root.raw_get('/K') if '/K' in root else None)
        if not is_struct_elem(kid) or prune(resolve(kid), None, pages, annotations, other_annotations) != Remains.NOTHING
    ]
    root[NameObject('/K')] = single_or_array(root_kids)
    elements: List[DictionaryObject] = []
    for_each_elem(root.raw_get('/K'), elements.append, set())
    remaining = {id(element) for element in elements}

    # Keep only the references to the remaining structure elements.
    for element in elements:
        if '/Ref' in element:
            references = [reference for reference in as_list(element.raw_get('/Ref')) if id(resolve(reference)) in remaining]
            if references:
                element[NameObject('/Ref')] = ArrayObject(references)
            else:
                del element[NameObject('/Ref')]

    # PDF/UA-2 requires that each item of a table of contents refers to its target. When the targets of a table of
    # contents are not selected, e.g. on the cover, make it a group of paragraphs.
    for element in elements:
        if element.get('/S') != '/TOC':
            continue
        items: List[DictionaryObject] = []
        for kid in as_list(element.raw_get('/K') if '/K' in element else None):
            item = resolve(kid)
            if isinstance(item, DictionaryObject) and is_struct_elem(item) and item.get('/S') == '/TOCI':
                items.append(item)
        if not items or any(refers_to_target(item) for item in items):
            continue
        element[NameObject('/S')] = NameObject('/Div')
        for item in items:
            item[NameObject('/S')] = NameObject('/P')

    if '/IDTree' in root:
        entries = read_tree(root.raw_get('/IDTree'), '/Names')
        names = ArrayObject()
        for key, value in zip(entries[::2], entries[1::2]):
            if id(resolve(value)) in remaining:
                names.extend([key, value])
        root[NameObject('/IDTree')] = writer._add_object(DictionaryObject({NameObject('/Names'): names}))

    if '/ParentTree' in root:
        entries = read_tree(root.raw_get('/ParentTree'), '/Nums')
        nums = ArrayObject()
        for key, value in sorted(zip(entries[::2], entries[1::2]), key=lambda entry: int(entry[0])):
            value_object = resolve(value)
            kept: Optional[PdfObject] = None
            if isinstance(value_object, ArrayObject):  # the parents of the marked content on a page or in a form XObject
                parents = ArrayObject(x if id(resolve(x)) in remaining else NullObject() for x in value_object)
                if any(id(resolve(x)) in remaining for x in value_object):
                    kept = parents
            elif isinstance(value_object, DictionaryObject) and id(value_object) in remaining:  # an annotation's parent
                kept = value
            if kept is not None:
                nums.extend([key, kept])
        root[NameObject('/ParentTree')] = writer._add_object(DictionaryObject({NameObject('/Nums'): nums}))
    return remaining


def outline_leaves_pages(item: Optional[PdfObject], pages: Set[int], seen: Set[int]) -> bool:
    """Return whether an outline item or the following items refer to a page that is not selected."""
    item = resolve(item)
    while isinstance(item, DictionaryObject) and id(item) not in seen:
        seen.add(id(item))
        page = destination_page(item.raw_get('/Dest')) if '/Dest' in item else None
        if page is None and isinstance(resolve(item.get('/A')), DictionaryObject):
            action = item['/A']
            page = destination_page(action.raw_get('/D')) if '/D' in action else None
        if page is not None and id(page) not in pages:
            return True
        if outline_leaves_pages(item.raw_get('/First') if '/First' in item else None, pages, seen):
            return True
        item = resolve(item.get('/Next'))
    return False


def shift_page_labels(reader: PdfReader, first_page: int, last_page: int) -> Optional[DictionaryObject]:
    """Return the page labels of the pages first_page to last_page, or None if the input has no page labels."""
    root = reader.trailer['/Root']
    if '/PageLabels' not in root:
        return None
    entries = read_tree(root.raw_get('/PageLabels'), '/Nums')
    ranges = sorted(((int(key), resolve(value)) for key, value in zip(entries[::2], entries[1::2])), key=lambda r: r[0])
    nums = ArrayObject()
    for index, (start, label) in enumerate(ranges):
        end = ranges[index + 1][0] - 1 if index + 1 < len(ranges) else last_page
        if end < first_page or start > last_page:
            continue
        if not isinstance(label, DictionaryObject):
            raise ValueError('Invalid page label dictionary')
        label = DictionaryObject({NameObject(key): value for key, value in label.items()})
        if start < first_page:
            label[NameObject('/St')] = NumberObject(int(label.get('/St', 1)) + first_page - start)
            start = first_page
        nums.extend([NumberObject(start - first_page), label])
    return DictionaryObject({NameObject('/Nums'): nums})


def collect_garbage(writer: PdfWriter, pages: Set[int]) -> None:
    """Drop the objects that are not reachable from the trailer. Fail if a page that is not selected is reachable."""
    reachable: Set[int] = set()
    stack: List[tuple] = [(writer.root_object.indirect_reference, '/Root')]
    info = writer._info
    if info is not None:
        stack.append((info if isinstance(info, IndirectObject) else info.indirect_reference, '/Info'))
    other_pages: List[str] = []
    while stack:
        obj, path = stack.pop()
        if isinstance(obj, IndirectObject):
            if obj.pdf is not writer:
                raise ValueError(f'{path} refers to an object of another PDF')
            if obj.idnum in reachable:
                continue
            reachable.add(obj.idnum)
            obj = writer._objects[obj.idnum - 1]
            if isinstance(obj, DictionaryObject) and obj.get('/Type') == '/Page' and id(obj) not in pages:
                other_pages.append(path)
                continue
        if isinstance(obj, DictionaryObject):
            stack.extend((value, f'{path}{key}') for key, value in obj.items())
        elif isinstance(obj, ArrayObject):
            stack.extend((value, f'{path}[{index}]') for index, value in enumerate(obj))
    if other_pages:
        raise ValueError(f'Objects refer to {len(other_pages)} pages that are not selected, e.g. {other_pages[:5]}')
    for index in range(len(writer._objects)):
        if index + 1 not in reachable:
            writer._objects[index] = None


def extract_pages(reader: PdfReader, first_page: int, last_page: int,
                  page_url: Callable[[int], Optional[str]]) -> PdfWriter:
    """Extract the physical pages first_page to last_page (numbered from zero) from a PDF.

    Links to the other pages are replaced with links to the URLs that page_url returns for the numbers of their
    target pages (numbered from zero), or they lose their target if page_url returns None.
    """
    writer = PdfWriter(clone_from=reader)
    writer.pdf_header = reader.pdf_header
    catalog = writer.root_object

    all_pages: List[DictionaryObject] = []
    for page in writer.pages:
        page_object = resolve(page.indirect_reference)
        if not isinstance(page_object, DictionaryObject):
            raise ValueError('Invalid page reference')
        all_pages.append(page_object)
    page_numbers = {id(page): number for number, page in enumerate(all_pages)}
    selected = all_pages[first_page:last_page + 1]
    pages = {id(page) for page in selected}
    annotations: Set[int] = set()
    other_annotations: Set[int] = set()
    for page in all_pages:
        for annotation in as_list(page.raw_get('/Annots') if '/Annots' in page else None):
            (annotations if id(page) in pages else other_annotations).add(id(resolve(annotation)))

    # Determine the pages of the named destinations.
    named_destinations: Dict[str, DictionaryObject] = dict()
    names = resolve(catalog.get('/Names'))
    if isinstance(names, DictionaryObject) and '/Dests' in names:
        entries = read_tree(names.raw_get('/Dests'), '/Names')
        for key, value in zip(entries[::2], entries[1::2]):
            page = destination_page(value)
            if page is not None:
                named_destinations[str(key)] = page
    old_destinations = resolve(catalog.get('/Dests'))
    if isinstance(old_destinations, DictionaryObject):
        for key in old_destinations:
            page = destination_page(old_destinations.raw_get(key))
            if page is not None:
                named_destinations[str(key)[1:]] = page

    # Replace the links to the other pages.
    for page in selected:
        for annotation in as_list(page.raw_get('/Annots') if '/Annots' in page else None):
            annotation = resolve(annotation)
            action = resolve(annotation.get('/A')) if isinstance(annotation, DictionaryObject) else None
            if not isinstance(action, DictionaryObject) or action.get('/S') != '/GoTo' or '/D' not in action:
                continue
            destination = resolve(action.raw_get('/D'))
            if isinstance(destination, (str, NameObject)):
                target = named_destinations.get(str(destination)[1:] if isinstance(destination, NameObject) else str(destination))
            else:
                target = destination_page(destination)
            if target is None or id(target) in pages or id(target) not in page_numbers:
                continue
            url = page_url(page_numbers[id(target)])
            if url is None:
                del annotation[NameObject('/A')]
            else:
                annotation[NameObject('/A')] = DictionaryObject({
                    NameObject('/S'): NameObject('/URI'),
                    NameObject('/URI'): TextStringObject(url),
                })

    # Keep only the selected pages and number them as in the input.
    page_labels = shift_page_labels(reader, first_page, last_page)
    for page_number in reversed(range(len(all_pages))):
        if not first_page <= page_number <= last_page:
            writer.remove_page(page_number)
    if page_labels is not None:
        catalog[NameObject('/PageLabels')] = writer._add_object(page_labels)

    # Reduce the structure tree to the selected pages.
    remaining: Optional[Set[int]] = None
    struct_tree_root = resolve(catalog.get('/StructTreeRoot'))
    if isinstance(struct_tree_root, DictionaryObject):
        remaining = prune_struct_tree(writer, struct_tree_root, pages, annotations, other_annotations)
        for page in selected:
            for annotation in as_list(page.raw_get('/Annots') if '/Annots' in page else None):
                annotation_object = resolve(annotation)
                action = resolve(annotation_object.get('/A')) if isinstance(annotation_object, DictionaryObject) else None
                if isinstance(action, DictionaryObject) and '/SD' in action:
                    structure_destination = as_list(action.raw_get('/SD'))
                    if not structure_destination or id(resolve(structure_destination[0])) not in remaining:
                        del action[NameObject('/SD')]

    # Remove the named destinations of the other pages and make the open action show a selected page.
    if isinstance(names, DictionaryObject) and '/Dests' in names:
        entries = read_tree(names.raw_get('/Dests'), '/Names')
        kept_names = ArrayObject()
        for key, value in zip(entries[::2], entries[1::2]):
            page = destination_page(value)
            if page is None or id(page) in pages:
                kept_names.extend([key, value])
        names[NameObject('/Dests')] = writer._add_object(DictionaryObject({NameObject('/Names'): kept_names}))
    if isinstance(old_destinations, DictionaryObject):
        for key in list(old_destinations):
            page = destination_page(old_destinations.raw_get(key))
            if page is not None and id(page) not in pages:
                del old_destinations[key]
    first_page_destination = ArrayObject([selected[0].indirect_reference, NameObject('/Fit')])
    open_action = resolve(catalog.get('/OpenAction'))
    if isinstance(open_action, ArrayObject):
        page = destination_page(open_action)
        if page is not None and id(page) not in pages:
            catalog[NameObject('/OpenAction')] = first_page_destination
    elif isinstance(open_action, DictionaryObject):
        page = destination_page(open_action.raw_get('/D')) if '/D' in open_action else None
        if page is not None and id(page) not in pages:
            open_action[NameObject('/D')] = first_page_destination
        if '/SD' in open_action:
            structure_destination = as_list(open_action.raw_get('/SD'))
            if not structure_destination or remaining is None or id(resolve(structure_destination[0])) not in remaining:
                del open_action[NameObject('/SD')]
    outlines = resolve(catalog.get('/Outlines'))
    if isinstance(outlines, DictionaryObject) and outline_leaves_pages(outlines.raw_get('/First') if '/First' in outlines else None,
                                                                       pages, set()):
        del catalog[NameObject('/Outlines')]

    collect_garbage(writer, pages)
    return writer

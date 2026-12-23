"""Hegel generators for generating Draft.js ContentState fixtures.

Shared building blocks for property-based tests. Keep generators here rather
than inline in test modules so they can be composed and reused across
`tests/test_properties.py` and any future property-based test module.
"""

from typing import cast

import hegel
from hegel import TestCase
from hegel import generators as gs

from draftjs_exporter import (
    BLOCK_TYPES,
    INLINE_STYLES,
    Block,
    ContentState,
    EntityMap,
    EntityRange,
    InlineStyleRange,
)

# A representative subset of block types/styles – enough to exercise nesting,
# nested lists, and inline style overlap without inflating the search space
# with rarely-interacting variants.
BLOCK_TYPE_VALUES = [
    BLOCK_TYPES.UNSTYLED,
    BLOCK_TYPES.HEADER_ONE,
    BLOCK_TYPES.UNORDERED_LIST_ITEM,
    BLOCK_TYPES.ORDERED_LIST_ITEM,
    BLOCK_TYPES.BLOCKQUOTE,
    BLOCK_TYPES.ATOMIC,
]

STYLE_VALUES = [
    INLINE_STYLES.BOLD,
    INLINE_STYLES.ITALIC,
    INLINE_STYLES.UNDERLINE,
    INLINE_STYLES.STRIKETHROUGH,
]

ENTITY_TYPE_VALUE = "LINK"

# Text likely to trigger offset/length edge cases: empty, unicode, and
# combining characters, alongside plain ASCII. Exclude controls ("Cc"),
# lone surrogates ("Cs"), and the two BMP noncharacters that lxml rejects
# as invalid XML content.
block_text = gs.text(
    exclude_categories=["Cs", "Cc"],
    exclude_characters="\ufffe\uffff",
    max_size=40,
)

# Text for Markdown escaping properties. Like ``block_text``, but with a
# high density of line endings: CommonMark recognizes \n, \r\n, and lone
# \r, all of which must count as line starts for escaping.
escapable_text = gs.lists(
    gs.characters(exclude_categories=["Cs", "Cc"]) | gs.sampled_from("\n\r"),
    max_size=40,
).map("".join)


@hegel.composite
def style_range(tc: TestCase, text: str) -> InlineStyleRange:
    """Build a single inline style range valid for the given text."""
    offset = tc.draw(gs.integers(min_value=0, max_value=len(text)))
    length = tc.draw(gs.integers(min_value=0, max_value=len(text) - offset))
    return {
        "offset": offset,
        "length": length,
        "style": tc.draw(gs.sampled_from(STYLE_VALUES)),
    }


@hegel.composite
def entity_ranges(tc: TestCase, text: str, entity_keys: list[int]) -> list[EntityRange]:
    """Valid entityRanges referencing the given entity keys.

    Unlike style ranges, entity ranges are generated non-overlapping: in
    Draft.js's own model each character belongs to at most one entity, so
    two different entities can never share a character. Ranges that
    overlap (whether identical spans or improperly-nested spans) are not
    realistic input from a Draft.js editor - see docs/CONTRIBUTING.md for
    the corresponding "assumes properly nested/disjoint ranges" note on
    EntityState.
    """
    text_length = len(text)
    if not entity_keys or text_length == 0:
        return []

    num_segments = tc.draw(gs.integers(min_value=1, max_value=min(4, text_length)))
    cuts = sorted(
        tc.draw(
            gs.lists(
                gs.integers(min_value=0, max_value=text_length),
                min_size=num_segments - 1,
                max_size=num_segments - 1,
                unique=True,
            )
        )
    )
    bounds = [0, *cuts, text_length]

    entity_ranges_list: list[EntityRange] = []
    for start, stop in zip(bounds, bounds[1:]):
        if start == stop:
            continue
        if tc.draw(gs.booleans()):
            entity_ranges_list.append(
                {
                    "offset": start,
                    "length": stop - start,
                    "key": tc.draw(gs.sampled_from(entity_keys)),
                }
            )

    return entity_ranges_list


@hegel.composite
def blocks(tc: TestCase, entity_keys: list[int]) -> Block:
    """A single Draft.js block, with in-bounds style/entity ranges."""
    text = tc.draw(block_text)
    return {
        "key": tc.draw(
            gs.text(
                alphabet=gs.characters(min_codepoint=97, max_codepoint=122),
                min_size=5,
                max_size=5,
            )
        ),
        "text": text,
        "type": tc.draw(gs.sampled_from(BLOCK_TYPE_VALUES)),
        "depth": tc.draw(gs.integers(min_value=0, max_value=4)),
        "inlineStyleRanges": tc.draw(gs.lists(style_range(text), max_size=4)),
        "entityRanges": tc.draw(entity_ranges(text, entity_keys)),
    }


@hegel.composite
def content_states(tc: TestCase, max_blocks: int = 6) -> ContentState:
    """A full ContentState: an entityMap plus a list of consistent blocks."""
    num_entities = tc.draw(gs.integers(min_value=0, max_value=10))
    # Entity ranges reference entities by integer key; the entityMap looks
    # them up by their string form (see Command.from_entity_ranges).
    entity_keys = list(range(num_entities))
    entity_map: EntityMap = {
        str(key): {
            "type": ENTITY_TYPE_VALUE,
            "mutability": "MUTABLE",
            "data": {"url": "https://example.com"},
        }
        for key in entity_keys
    }

    block_list = tc.draw(gs.lists(blocks(entity_keys), min_size=0, max_size=max_blocks))

    return {"entityMap": entity_map, "blocks": block_list}


# Common HTML/JS injection fragments, used to check that block text and
# entity `data` can never break out of the tag/attribute they're rendered
# into (see docs/SECURITY.md#tampering). Each fragment contains at least one
# character (<, >, ", ') that must be escaped for the fragment to stay inert.
DANGEROUS_FRAGMENTS = [
    "<script>alert(1)</script>",
    '"><img src=x onerror=alert(1)>',
    "'><svg onload=alert(1)>",
    "</p><script>alert(1)</script><p>",
    '"',
    "'",
    "<",
    ">",
    "&",
]

dangerous_text = gs.lists(
    gs.sampled_from(DANGEROUS_FRAGMENTS), min_size=1, max_size=3
).map("".join)
"""Text built from concatenated XSS payload fragments rather than arbitrary unicode."""


@hegel.composite
def dangerous_content_states(tc: TestCase) -> ContentState:
    """A single-block ContentState whose block text and entity `url` data
    are drawn from `DANGEROUS_FRAGMENTS`, to check that rendering escapes
    them rather than letting them become real markup or attributes.
    """
    text = tc.draw(dangerous_text)
    entity_url = tc.draw(dangerous_text)

    # An entity range referencing the whole (non-empty) block text, so the
    # `link` entity decorator wraps it in an <a href="{entity_url}">.
    entity_ranges: list[EntityRange] = (
        [{"offset": 0, "length": len(text), "key": 0}] if text else []
    )

    return {
        "entityMap": {
            "0": {
                "type": ENTITY_TYPE_VALUE,
                "mutability": "MUTABLE",
                "data": {"url": entity_url},
            }
        },
        "blocks": [
            {
                "key": "aaaaa",
                "text": text,
                "type": BLOCK_TYPES.UNSTYLED,
                "depth": 0,
                "inlineStyleRanges": [],
                "entityRanges": entity_ranges,
            }
        ],
    }


# Text that survives a Markdown export → import round-trip unchanged:
# no Markdown-special characters, no leading/trailing whitespace quirks.
safe_block_text = (
    gs.text(
        alphabet=gs.characters(categories=["Ll", "Lu", "Nd"], include_characters=" "),
        min_size=1,
        max_size=20,
    )
    .map(str.strip)
    .filter(bool)
)

ROUNDTRIP_BLOCK_TYPES = [
    BLOCK_TYPES.UNSTYLED,
    BLOCK_TYPES.HEADER_ONE,
    BLOCK_TYPES.BLOCKQUOTE,
    BLOCK_TYPES.UNORDERED_LIST_ITEM,
    BLOCK_TYPES.ORDERED_LIST_ITEM,
]

# CODE is excluded: the Markdown exporter cannot represent code spans
# overlapping other styles (the other style's markers end up inside the
# span's literal content), so such ranges cannot round-trip.
ROUNDTRIP_STYLES = [INLINE_STYLES.BOLD, INLINE_STYLES.ITALIC]


def draw_nonempty_style_ranges(
    tc: TestCase, text: str, style_values: list[str], *, min_size: int = 0
) -> list[InlineStyleRange]:
    """Draw at most one nonempty span per style for nonempty text."""
    styles = tc.draw(
        gs.lists(
            gs.sampled_from(style_values),
            unique=True,
            min_size=min_size,
            max_size=len(style_values),
        )
    )
    ranges: list[InlineStyleRange] = []
    for style in styles:
        offset = tc.draw(gs.integers(min_value=0, max_value=len(text) - 1))
        length = tc.draw(gs.integers(min_value=1, max_value=len(text) - offset))
        ranges.append({"offset": offset, "length": length, "style": style})
    return ranges


@hegel.composite
def roundtrip_blocks(tc: TestCase) -> Block:
    """A block whose type, text, and styles survive a Markdown round-trip.

    Style ranges use unique styles per block: real Draft.js editors
    merge same-style ranges, so duplicates and same-style overlaps
    never occur in practice (and export as literal marker runs).
    """
    text = tc.draw(safe_block_text)
    style_ranges = draw_nonempty_style_ranges(tc, text, ROUNDTRIP_STYLES)
    return {
        "key": tc.draw(
            gs.text(
                alphabet=gs.characters(min_codepoint=97, max_codepoint=122),
                min_size=5,
                max_size=5,
            )
        ),
        "text": text,
        "type": tc.draw(gs.sampled_from(ROUNDTRIP_BLOCK_TYPES)),
        "depth": 0,
        "inlineStyleRanges": style_ranges,
        "entityRanges": [],
    }


@hegel.composite
def roundtrip_content_states(tc: TestCase) -> ContentState:
    """Content states limited to constructs both engines support."""
    return {
        "entityMap": {},
        "blocks": tc.draw(gs.lists(roundtrip_blocks(), min_size=0, max_size=4)),
    }


LIST_ITEM_TYPES = [BLOCK_TYPES.UNORDERED_LIST_ITEM, BLOCK_TYPES.ORDERED_LIST_ITEM]

OTHER_BLOCK_TYPES = [BLOCK_TYPES.UNSTYLED, BLOCK_TYPES.BLOCKQUOTE]


@hegel.composite
def nested_list_content_states(tc: TestCase) -> ContentState:
    """Blocks mixing lists, quotes, and paragraphs.

    A list item either continues its predecessor's list (same depth, a nested
    depth, or a shallower one), or starts a new list: at depth 0, or at depth
    1 with no preceding parent, the shape the exporter handles by
    synthesizing a wrapper node (see wrapper_state.py).
    """
    blocks: list[Block] = []
    for _ in range(tc.draw(gs.integers(min_value=0, max_value=5))):
        previous = blocks[-1] if blocks else None
        if (
            previous is not None
            and previous.get("type") in LIST_ITEM_TYPES
            and tc.draw(gs.booleans())
        ):
            type_ = tc.draw(gs.sampled_from(LIST_ITEM_TYPES))
            depth = tc.draw(
                gs.integers(min_value=0, max_value=previous.get("depth", 0) + 1)
            )
        else:
            type_ = tc.draw(gs.sampled_from([*LIST_ITEM_TYPES, *OTHER_BLOCK_TYPES]))
            depth = 0
            if type_ in LIST_ITEM_TYPES and tc.draw(gs.booleans()):
                depth = 1
        blocks.append(
            {
                "key": f"{len(blocks):05d}",
                "text": tc.draw(safe_block_text),
                "type": type_,
                "depth": depth,
                "inlineStyleRanges": [],
                "entityRanges": [],
            }
        )
    return {"entityMap": {}, "blocks": blocks}


@hegel.composite
def long_list_content_states(tc: TestCase) -> ContentState:
    """A single list long enough for its markers to reach multiple digits,
    with optional items nested under it.
    """
    type_ = tc.draw(gs.sampled_from(LIST_ITEM_TYPES))
    blocks: list[Block] = [
        {
            "key": f"{index:05d}",
            "text": f"item {index}",
            "type": type_,
            "depth": 0,
            "inlineStyleRanges": [],
            "entityRanges": [],
        }
        for index in range(tc.draw(gs.integers(min_value=1, max_value=12)))
    ]
    for index in range(tc.draw(gs.integers(min_value=0, max_value=3))):
        blocks.append(
            {
                "key": f"nested{index:05d}",
                "text": f"nested {index}",
                "type": tc.draw(gs.sampled_from(LIST_ITEM_TYPES)),
                "depth": tc.draw(gs.integers(min_value=1, max_value=2)),
                "inlineStyleRanges": [],
                "entityRanges": [],
            }
        )
    return {"entityMap": {}, "blocks": blocks}


@hegel.composite
def linked_styled_content_states(tc: TestCase) -> ContentState:
    """A block whose text is covered by a link and by inline styles.

    Styles use unique styles per block, as real editors merge same-style
    ranges (see roundtrip_blocks). The link and style boundaries do not
    align, so the exporter has to split the text into segments.
    """
    text = tc.draw(safe_block_text)
    styles = draw_nonempty_style_ranges(tc, text, ROUNDTRIP_STYLES)

    offset = tc.draw(gs.integers(min_value=0, max_value=len(text)))
    length = tc.draw(gs.integers(min_value=0, max_value=len(text) - offset))

    return {
        "entityMap": {
            "0": {
                "type": ENTITY_TYPE_VALUE,
                "mutability": "MUTABLE",
                "data": {"url": "https://example.com"},
            }
        },
        "blocks": [
            {
                "key": "aaaaa",
                "text": text,
                "type": BLOCK_TYPES.UNSTYLED,
                "depth": 0,
                "inlineStyleRanges": styles,
                "entityRanges": (
                    [{"offset": offset, "length": length, "key": 0}] if length else []
                ),
            }
        ],
    }


@hegel.composite
def inline_formatting_content_states(tc: TestCase) -> ContentState:
    """Generate a paragraph with independently positioned styles and links."""
    text = tc.draw(safe_block_text)
    style_ranges = draw_nonempty_style_ranges(tc, text, STYLE_VALUES, min_size=1)

    keys = [0, 1]
    return {
        "entityMap": {
            str(key): {
                "type": ENTITY_TYPE_VALUE,
                "mutability": "MUTABLE",
                "data": {"url": f"https://example.com/{key}"},
            }
            for key in keys
        },
        "blocks": [
            {
                "key": "aaaaa",
                "text": text,
                "type": BLOCK_TYPES.UNSTYLED,
                "inlineStyleRanges": style_ranges,
                "entityRanges": tc.draw(entity_ranges(text, keys)),
            }
        ],
    }


# Block keys the exporter falls back on when they are missing, per the
# ContentState contract (docs/contributing/architecture.md).
OPTIONAL_BLOCK_KEYS = (
    "type",
    "depth",
    "text",
    "data",
    "inlineStyleRanges",
    "entityRanges",
)


@hegel.composite
def sparse_content_states(tc: TestCase) -> ContentState:
    """Content states with optional block keys removed at random.

    The contract is that a block only has to be a mapping: these must render
    use the documented defaults and render the supplied text.
    """
    content_state = tc.draw(content_states())
    for block in content_state.get("blocks", []):
        fields = cast(dict[str, object], block)
        for key in OPTIONAL_BLOCK_KEYS:
            if key in fields and tc.draw(gs.booleans()):
                del fields[key]
    return content_state

import pytest

from services.caption_discipline import (
    CAPTION_DISCIPLINE_FIELDS,
    validate_caption_discipline,
)


VALID = {"captionSet": "truck-tok", "register": ["relatable_meme"], "slingshotShare": 0.5}


def test_valid_selection_is_returned_as_an_exact_copy():
    assert validate_caption_discipline(VALID) == VALID
    assert validate_caption_discipline({**VALID, "slingshotShare": None}) == {
        **VALID,
        "slingshotShare": None,
    }


@pytest.mark.parametrize("share", [0, 1, 0.0, 1.0, 0.25])
def test_share_in_range_is_accepted(share):
    assert validate_caption_discipline({**VALID, "slingshotShare": share}) == {
        **VALID,
        "slingshotShare": share,
    }


@pytest.mark.parametrize(
    "share",
    [
        True,
        False,
        -0.01,
        1.01,
        float("nan"),
        float("inf"),
        float("-inf"),
        "0.5",
        [],
        {},
    ],
)
def test_invalid_share_raises(share):
    with pytest.raises(ValueError, match="slingshotShare must be null or a number"):
        validate_caption_discipline({**VALID, "slingshotShare": share})


def test_booleans_are_never_accepted_as_share_numbers():
    # `bool` is an `int`, so True would otherwise read as 1 and False as 0.
    for share in (True, False):
        assert float(share) in (0.0, 1.0)
        with pytest.raises(ValueError):
            validate_caption_discipline({**VALID, "slingshotShare": share})


def test_extra_schema_key_is_refused():
    assert set(VALID) == CAPTION_DISCIPLINE_FIELDS
    with pytest.raises(ValueError, match="caption discipline schema mismatch"):
        validate_caption_discipline({**VALID, "captionBank": "meme"})


@pytest.mark.parametrize("missing", sorted(CAPTION_DISCIPLINE_FIELDS))
def test_missing_schema_key_is_refused(missing):
    partial = {key: value for key, value in VALID.items() if key != missing}
    with pytest.raises(ValueError, match="caption discipline schema mismatch"):
        validate_caption_discipline(partial)


def test_non_dict_selection_is_refused():
    for value in (None, [], "truck-tok", 1):
        with pytest.raises(ValueError, match="caption discipline schema mismatch"):
            validate_caption_discipline(value)


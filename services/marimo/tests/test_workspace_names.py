import pytest

from ellf_notebook import workspace


def test_vocalized_names_are_preserved():
    assert workspace.validate_workspace("مَشروع") == "مَشروع"
    assert workspace.validate_notebook("دَفْتَر.py") == "دَفْتَر.py"


def test_vocalized_names_do_not_allow_path_components():
    with pytest.raises(ValueError):
        workspace.validate_notebook("دَفْتَر/ملف.py")
